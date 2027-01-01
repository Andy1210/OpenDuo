//! A finger on the bottom edge, live: the swipe up that takes the panel's
//! window along, the swipe along the handle to the window used before or
//! after, two taps on the handle. What they mean is decided in
//! [`crate::handle`]; this does it to the windows.
//!
//! **The swipe up** is a carry like the one by a window's top
//! ([`crate::windrag`]: the same drag, targets, preview, span pad, flights
//! and stitching across the hinge), only that its picture shrinks with the
//! way up and that it can end at home or in the overview as well. It takes
//! what belongs together: both halves of a split, a window with its dialogs.
//! The clients are not told anything until the finger lifts: their last
//! buffers are drawn scaled.
//!
//! What is under the window meanwhile is the home screen: the panel's other
//! windows are not drawn ([`crate::windrag::Veil`]) until the window is back
//! or another one has come.
//!
//! A second finger on the panel does nothing until the first one is done. A
//! touch cancelled by the hardware puts the window back; a lock, a dark
//! panel, a turn or another pose ends the gesture at once
//! ([`DuoWc::gestures_drop`]).

use std::collections::{HashMap, HashSet};
use std::time::Instant;

use smithay::desktop::Window;
use smithay::output::Output;
use smithay::utils::{Logical, Point};
use tracing::{debug, info};

use crate::gesture::{Edge, SwipeKind};
use crate::handle::{self, Release, Step, Track};
use crate::overview::Rect;
use crate::spring::{Params, RectSpring, Spring};
use crate::state::{window_data, DuoWc, Placement, SwipeTouch};
use crate::windrag::{rect_of, tuple, untuple, Anim, FromBelow, Member, Veil, WindowDrag};

/// A finger sliding along the handle: the front window goes with it and the
/// one before (from the left) or after (from the right) comes in beside it.
pub struct Slide {
    /// The touch point.
    pub slot: u32,
    /// The panel.
    pub output: String,
    /// The panel's width.
    width: f64,
    /// Where the finger went down (x, global).
    start: f64,
    /// How far the windows are now.
    offset: f64,
    /// They have been under the finger once.
    follows: bool,
    track: Track,
    /// The windows that slide: where each is (global) and how far from its
    /// place it starts.
    windows: Vec<(Window, Rect, f64)>,
    /// The ones that show after a step back or on.
    previous: Option<Vec<Window>>,
    next: Option<Vec<Window>>,
}

/// The shell's surfaces that cover a panel's window: nothing is carried
/// from under them.
pub(crate) const COVERS: &[&str] = &["duo-quick", "duo-launcher", "duo-confirm", "duo-sim-pin"];

/// How far up a chain of parents is followed.
const MAX_PARENTS: usize = 8;

fn bounds(rects: impl Iterator<Item = Rect>) -> Option<Rect> {
    rects.reduce(|a, b| {
        let (x, y) = (a.x.min(b.x), a.y.min(b.y));
        Rect::new(x, y, (a.x + a.w).max(b.x + b.w) - x, (a.y + a.h).max(b.y + b.h) - y)
    })
}

impl DuoWc {
    /// Whether a panel shows the handle now (and takes its gestures).
    pub fn handle_shown(&self, output: &Output) -> bool {
        let name = output.name();
        let android_full = || self.topmost_on(output).is_some_and(|w| *window_data(&w).android_full.borrow());
        handle::Shows {
            enabled: self.carry.handle && self.edge_swipe,
            lit: self.is_lit(&name) && self.pose.in_use(&name),
            locked: self.lock.locked,
            ambient: self.ambient.is_some(),
            fullscreen: !self.overview_on(output)
                && (crate::render::fullscreen_in_front(&self.space, output) || android_full()),
            desk: self.no_carry_here(&name),
        }
        .shown()
    }

    /// An output whose windows are not a phone's: a desk, laptop mode's
    /// keyboard, a display, the display's touchpad.
    fn no_carry_here(&self, name: &str) -> bool {
        self.is_desk_output(name)
            || self.is_laptop_keys(name)
            || crate::extout::is_external(name)
            || self.trackpad.panel.as_deref() == Some(name)
    }

    /// Whether a finger or the pen at `at` (global) is on the handle.
    pub fn on_handle(&self, output: &str, at: Point<f64, Logical>) -> bool {
        let Some(output) = self.output_by_name(output).filter(|o| self.handle_shown(o)) else {
            return false;
        };
        self.space.output_geometry(&output).is_some_and(|g| {
            let g = rect_of(g);
            let area = crate::gesture::Area { x: g.x, y: g.y, w: g.w, h: g.h };
            handle::on_bar(area, at.x, at.y, self.edge_zone)
        })
    }

    /// Whether a finger from the bottom edge is moving windows now.
    pub fn bottom_gesture(&self) -> bool {
        self.carry.slide.is_some() || self.carry.drag.as_ref().is_some_and(|d| d.below.is_some())
    }

    /// Whether a finger going down on `output` now is a second one on a
    /// panel whose window a first one moves: nobody's.
    pub fn second_finger(&self, output: &str) -> bool {
        if self.carry.slide.as_ref().is_some_and(|s| s.output == output) {
            return true;
        }
        self.carry.drag.as_ref().is_some_and(|d| {
            let spans = *window_data(&d.window).placement.borrow() == Placement::Span;
            d.below.as_ref().is_some_and(|b| spans || b.panel == output)
        })
    }

    /// Whether the finger that carries can get to the hinge: not up from
    /// the upper of two stacked panels, whose bottom edge it is.
    pub(crate) fn swipe_reaches_hinge(&self) -> bool {
        let Some(below) = self.carry.drag.as_ref().and_then(|d| d.below.as_ref()) else {
            return true;
        };
        let panels = self.snap_panels(u64::MAX);
        let rects: Vec<Rect> = panels.iter().map(|p| p.rect).collect();
        let index = panels.iter().position(|p| p.name == below.panel);
        match (crate::snap::hinge(&rects), index) {
            (Some(h), Some(i)) => h.facing_side(i) != Some(crate::split::Side::Bottom),
            _ => false,
        }
    }

    /// The window a dialog belongs to, through all its parents (itself
    /// without one).
    pub(crate) fn root_window(&self, window: &Window) -> Window {
        let mut root = window.clone();
        for _ in 0..MAX_PARENTS {
            let parent = root
                .toplevel()
                .and_then(|t| t.parent())
                .and_then(|p| self.window_for_surface(&p))
                .or_else(|| self.x11_parent(&root));
            match parent {
                Some(parent) if parent != root => root = parent,
                _ => break,
            }
        }
        root
    }

    /// A panel's windows in groups that belong together (a window and its
    /// dialogs, the halves of a split), front first; the windows set aside
    /// are apart from the shown ones only by [`Self::is_minimized`].
    fn panel_groups(&self, output: &Output) -> Vec<Vec<Window>> {
        let split = self.active_split(output);
        let stack: Vec<(Window, u64)> = self
            .space
            .elements()
            .rev()
            .filter(|w| self.is_on(w, output) && !self.is_accessory(w) && !self.is_small(w))
            .map(|w| {
                // Named by its root; a split's halves both by the first one.
                let root = window_data(&self.root_window(w)).id;
                let name = split.as_ref().filter(|s| s.has(root)).map(|s| s.first).unwrap_or(root);
                (w.clone(), name)
            })
            .collect();
        let mut groups: Vec<(u64, Vec<Window>)> = Vec::new();
        for (window, name) in stack {
            match groups.iter_mut().find(|(n, _)| *n == name) {
                Some((_, group)) => group.push(window),
                None => groups.push((name, vec![window])),
            }
        }
        // A dialog of nobody known (a portal's) belongs to what it is over.
        let mut out: Vec<Vec<Window>> = Vec::new();
        for (_, group) in groups {
            match out.last_mut() {
                Some(last) if last.iter().all(|w| self.is_dialog(w)) => last.extend(group),
                _ => out.push(group),
            }
        }
        out
    }

    /// The group a panel shows in front, front first (nothing: home).
    fn front_group(&self, output: &Output) -> Vec<Window> {
        let mut groups = self.panel_groups(output);
        for group in &mut groups {
            group.retain(|w| !self.is_minimized(w));
        }
        groups.into_iter().find(|g| !g.is_empty()).unwrap_or_default()
    }

    /// A group's own window: the frontmost that is no dialog.
    fn main_of(&self, group: &[Window]) -> Option<Window> {
        group.iter().find(|w| !self.is_dialog(w)).or_else(|| group.first()).cloned()
    }

    /// Hide what else is on a panel while a finger moves `moving`.
    fn veil_over(&mut self, output: &Output, moving: &[&Window]) {
        let hidden: HashSet<u64> = self
            .space
            .elements()
            .filter(|w| self.is_on(w, output) && !moving.contains(w) && !self.is_small(w))
            .map(|w| window_data(w).id)
            .collect();
        let until = moving.iter().map(|w| window_data(w).id).collect();
        self.carry.veil = Some(Veil { panel: output.name(), hidden, until });
    }

    /// A swipe up from the bottom edge of `output` starts, the finger down
    /// at `start` and now at `at`: the panel's window goes with it. False:
    /// nothing to take (home, the overview or a page of the shell shows, a
    /// desk, another carry goes on).
    pub fn swipe_carry_begin(
        &mut self,
        slot: u32,
        output: &str,
        start: Point<f64, Logical>,
        at: Point<f64, Logical>,
    ) -> bool {
        if self.lock.locked
            || self.taskview.open
            || self.carry.drag.is_some()
            || self.carry.slide.is_some()
            || self.no_carry_here(output)
            || self.layer_shown(output, COVERS)
        {
            return false;
        }
        let Some(out) = self.output_by_name(output) else {
            return false;
        };
        let Some(panel) = self.space.output_geometry(&out).map(rect_of) else {
            return false;
        };
        let group = self.front_group(&out);
        let Some(window) = self.main_of(&group) else {
            return false;
        };
        let rects: Vec<(Window, Rect)> =
            group.iter().filter_map(|w| Some((w.clone(), self.window_rect(w)?))).collect();
        let Some(base) = bounds(rects.iter().map(|(_, r)| *r)).filter(|b| b.w >= 1.0 && b.h >= 1.0) else {
            return false;
        };
        let members: Vec<Member> = rects
            .into_iter()
            .map(|(window, r)| Member {
                window,
                share: ((r.x - base.x) / base.w, (r.y - base.y) / base.h, r.w / base.w, r.h / base.h),
            })
            .collect();
        let id = window_data(&window).id;
        info!(id, output, windows = members.len(), "window taken up from the bottom edge");
        self.landing_forget();
        let now = Instant::now();
        // Still flying from the last gesture: from where it is.
        let flying = members
            .iter()
            .find(|m| m.window == window)
            .and_then(|m| Some(self.carry.anims.get(&id)?.rect.whole(m.share, now)));
        let ghost = flying.unwrap_or_else(|| RectSpring::new(tuple(base), tuple(base), now, Params::SNAPPY));
        for m in &members {
            self.carry.anims.remove(&window_data(&m.window).id);
        }
        let moving: Vec<&Window> = members.iter().map(|m| &m.window).collect();
        self.veil_over(&out, &moving);
        self.carry.drag = Some(WindowDrag {
            slot,
            window,
            grip: ((start.x - base.x) / base.w, (start.y - base.y).clamp(0.0, base.h)),
            size: (base.w, base.h),
            members,
            below: Some(FromBelow {
                panel: output.to_owned(),
                start: (start.x, start.y),
                base,
                panel_h: panel.h,
                left_band: false,
            }),
            swaps: true,
            at,
            output: output.to_owned(),
            target: None,
            ghost,
            led: None,
            preview: None,
            arrived: None,
            pad_open: false,
            small_open: false,
        });
        self.drag_retarget();
        self.events_dirty = true;
        self.queue_redraw_all();
        true
    }

    /// The sign over a finger that swipes up: an arrow, the overview's once it
    /// stops. Not while a pad or the other panel is where the window goes.
    pub fn up_hint(&self, output: &Output) -> Option<crate::fx::UpHint> {
        let name = output.name();
        let touch =
            self.swipes.values().find(|t| t.swipe.edge == Edge::Bottom && t.output == name && !t.done)?;
        let travel = touch.swipe.travel();
        if self.carry.drag.as_ref().is_some_and(|d| d.below.is_none() || d.target.is_some())
            || self.carry.slide.is_some()
            || self.taskview.open
            || travel < handle::SMALL
            || self.no_carry_here(&name)
            || self.layer_shown(&name, COVERS)
        {
            return None;
        }
        let g = self.space.output_geometry(output)?;
        Some(crate::fx::UpHint {
            at: (touch.swipe.at.0 - g.loc.x as f64, touch.swipe.at.1 - g.loc.y as f64),
            share: ((travel - handle::SMALL) / (handle::LIFT - handle::SMALL)).clamp(0.0, 1.0),
            stopped: travel >= handle::LIFT && touch.still_since.elapsed().as_millis() >= handle::STOPPED_MS,
            panel_w: g.size.w as f64,
        })
    }

    /// Whether the swipe's finger standing still now opens the overview.
    pub fn swipe_may_hold(&self, touch: &SwipeTouch) -> bool {
        let aiming = self.carry.drag.as_ref().is_some_and(|d| d.below.is_some() && d.target.is_some());
        handle::may_hold(touch.swipe.travel(), aiming)
    }

    /// A swipe up from the bottom edge lifts: what it takes along goes where
    /// it means. What is left to do (and to tell the shell) comes back:
    /// `Short`, `Long` or nothing.
    pub fn swipe_lifted(&mut self, slot: u32, touch: &SwipeTouch, time: u32) -> Option<SwipeKind> {
        let carried = self.carry.drag.as_ref().is_some_and(|d| d.slot == slot && d.below.is_some());
        let velocity = touch.track.velocity(time);
        let (mut target, mut flick) = (None, None);
        if let (true, Some(drag)) = (carried, self.carry.drag.as_ref()) {
            target = drag.target.clone();
            let panels = self.snap_panels(window_data(&drag.window).id);
            if let Some(index) = panels.iter().position(|p| p.name == touch.output) {
                let field = handle::Field {
                    panels: &panels,
                    index,
                    spans: *window_data(&drag.window).placement.borrow() == Placement::Span,
                    left_band: true,
                };
                flick = handle::flick_target(&field, velocity);
            }
        }
        let release = handle::release(&handle::Lift {
            travel: touch.swipe.travel(),
            furthest: touch.furthest,
            velocity,
            panel_h: touch.panel_h,
            stopped: touch.still_since.elapsed().as_millis() >= handle::STOPPED_MS,
            home: self.output_by_name(&touch.output).is_some_and(|o| self.topmost_on(&o).is_none()),
            target,
            flick,
        });
        info!(
            output = touch.output,
            travel = touch.swipe.travel().round(),
            vx = velocity.0.round(),
            vy = velocity.1.round(),
            carried,
            ?release,
            "swipe up let go"
        );
        match release {
            Release::Back => {
                self.swipe_settle("not far enough, or back again");
                None
            }
            Release::Short => {
                self.swipe_settle("a short swipe");
                Some(SwipeKind::Short)
            }
            Release::Hold => Some(SwipeKind::Hold),
            Release::Long => {
                self.swipe_leaves();
                Some(SwipeKind::Long)
            }
            Release::Throw(target) => {
                if let Some(drag) = self.carry.drag.as_mut() {
                    drag.target = Some(target);
                }
                self.drag_put_down(time);
                None
            }
        }
    }

    /// The window taken up goes back into its place.
    pub fn swipe_settle(&mut self, why: &str) {
        let Some(drag) = self.carry.drag.take_if(|d| d.below.is_some()) else {
            return;
        };
        debug!(why, "the window goes back into its place");
        self.carry.gfx.forget("drag/");
        self.fly_members(&drag);
        self.flight_timing_start(window_data(&drag.window).id);
        self.events_dirty = true;
        self.queue_redraw_all();
    }

    /// The window taken up fades on its way home ([`DuoWc::go_home`] sets it
    /// aside).
    fn swipe_leaves(&mut self) {
        let Some(mut drag) = self.carry.drag.take_if(|d| d.below.is_some()) else {
            return;
        };
        self.carry.gfx.forget("drag/");
        let panel = self
            .output_by_name(&drag.output)
            .and_then(|o| self.space.output_geometry(&o))
            .map(rect_of)
            .unwrap_or(Rect::new(0.0, 0.0, drag.size.0, drag.size.1));
        let now = Instant::now();
        let round = Spring::at(drag.radius(now), now, Params::SMOOTH);
        if self.carry.animate {
            let to = handle::home_exit(untuple(drag.ghost.value(now)), panel);
            drag.ghost.steer(tuple(to), now, Params::SMOOTH);
            for m in &drag.members {
                let rect = drag.ghost.part(m.share, now);
                let alpha = Spring::new(1.0, 0.0, now, Params::SMOOTH);
                let anim = Anim { leaving: true, round, ..Anim::new(rect, alpha) };
                self.carry.anims.insert(window_data(&m.window).id, anim);
            }
        }
        self.flight_timing_start(window_data(&drag.window).id);
        self.queue_redraw_all();
    }

    /// What was carried together flies on, each window to its place.
    pub(crate) fn fly_members(&mut self, drag: &WindowDrag) {
        let now = Instant::now();
        let radius = drag.radius(now);
        for m in &drag.members {
            if self.space.elements().any(|w| *w == m.window) {
                self.fly_on(&m.window, drag.ghost.part(m.share, now), radius);
            }
        }
    }

    /// Bring what was carried together to the front in its own order, the
    /// front one with the keyboard.
    pub(crate) fn raise_members(&mut self, members: &[Member]) {
        let windows: Vec<Window> = members.iter().map(|m| m.window.clone()).collect();
        self.raise_group(&windows);
    }

    fn raise_group(&mut self, group: &[Window]) {
        for (i, w) in group.iter().enumerate().rev() {
            if self.space.elements().any(|e| e == w) {
                self.space.raise_element(w, i == 0);
            }
        }
        self.follow_android_ime();
        self.refresh_keyboard_focus();
        self.queue_redraw_all();
    }

    /// What leaves the panel `to` when something from the other panel comes:
    /// what it shows, unless that spans or is carried itself.
    pub(crate) fn swapped_out(&self, to: &Output, carried: impl Fn(&Window) -> bool) -> Vec<Window> {
        let own = Placement::Output(to.name());
        let there = self.front_group(to);
        if there.iter().all(|w| *window_data(w).placement.borrow() == own && !carried(w)) {
            there
        } else {
            Vec::new()
        }
    }

    /// Put what was carried on the panel `to`; what that panel shows goes to
    /// the panel it came from. A split moves as a split, a window with its
    /// dialogs. A spanning window comes from both panels: nothing goes back,
    /// and one behind the arrival stays where it is.
    pub(crate) fn swap_onto(&mut self, members: &[Member], to: &str) {
        let arriving: Vec<Window> = members
            .iter()
            .map(|m| m.window.clone())
            .filter(|w| self.space.elements().any(|e| e == w))
            .collect();
        let (Some(main), Some(dest)) = (self.main_of(&arriving), self.output_by_name(to)) else {
            return;
        };
        let from = match &*window_data(&main).placement.borrow() {
            Placement::Output(name) if name != to => Some(name.clone()),
            _ => None,
        };
        let spans = *window_data(&main).placement.borrow() == Placement::Span;
        // The panel it leaves: a spanning one leaves the one the finger was on
        // (the other one's windows were never hidden).
        let vacated = from
            .clone()
            .or_else(|| self.carry.veil.as_ref().filter(|_| spans).map(|v| v.panel.clone()))
            .filter(|p| p != to);
        let on =
            |w: &Window, name: &str| *window_data(w).placement.borrow() == Placement::Output(name.into());
        let leaving = match &from {
            Some(_) => self.swapped_out(&dest, |w| arriving.contains(w)),
            None => Vec::new(),
        };
        let places: Vec<(Window, Option<Rect>)> =
            leaving.iter().map(|w| (w.clone(), self.window_rect(w))).collect();
        let mut moves: Vec<(u64, String)> =
            arriving.iter().filter(|w| !on(w, to)).map(|w| (window_data(w).id, to.to_owned())).collect();
        if let Some(from) = &from {
            moves.extend(leaving.iter().map(|w| (window_data(w).id, from.clone())));
        }
        info!(to, arriving = arriving.len(), leaving = leaving.len(), ?from, "windows change panels");
        let (splits, _) = crate::split::after_moves(&self.splits, &moves);
        self.splits = splits;
        for (id, output) in &moves {
            if let Some(w) = self.window_by_id(*id) {
                *window_data(&w).placement.borrow_mut() = Placement::Output(output.clone());
                *window_data(&w).saved.borrow_mut() = None;
            }
        }
        for w in arriving.iter().chain(&leaving) {
            self.android_laid_out(w);
        }
        self.place_all();
        if !leaving.is_empty() {
            self.raise_group(&leaving);
        }
        if self.is_lit(to) {
            self.active_output = Some(to.to_owned());
        }
        self.raise_group(&arriving);
        for (w, place) in places {
            if let Some(place) = place {
                self.animate_from(&w, place, 1.0, 1.0, Params::SNAPPY);
            }
        }
        let vacated = vacated.and_then(|n| self.output_by_name(&n));
        if let (true, Some(from)) = (leaving.is_empty(), vacated) {
            // What was behind it shows now: it grows in, not just appears.
            self.carry.veil = None;
            for w in self.front_group(&from).iter().filter(|w| on(w, &from.name())) {
                self.animate_open(w);
            }
        } else if let Some(veil) = self.carry.veil.as_mut() {
            // Until the other one has come.
            let coming: Vec<u64> = leaving.iter().map(|w| window_data(w).id).collect();
            veil.hidden.retain(|id| !coming.contains(id));
            veil.until.extend(coming);
        }
        self.announce_front(&main, "moved");
        self.events_dirty = true;
    }

    /// Two taps on the handle: the window on one panel or on both. False:
    /// nothing to do it to (the tap is the app's).
    pub fn handle_toggle(&mut self, output: &str) -> bool {
        if self.taskview.open || self.in_use().len() < 2 || self.layer_shown(output, COVERS) {
            return false;
        }
        let group = self.output_by_name(output).map(|o| self.front_group(&o)).unwrap_or_default();
        let Some(window) = self.main_of(&group) else {
            return false;
        };
        self.toggle_span(&window, "double tap on the handle");
        if group.len() > 1 {
            // Its dialogs stay in front of it.
            self.raise_group(&group);
        }
        true
    }

    /// A finger on the handle goes along it: the windows of the panel slide.
    /// False: there is none to slide.
    pub fn slide_begin(
        &mut self,
        slot: u32,
        output: &str,
        start: Point<f64, Logical>,
        at: Point<f64, Logical>,
        time: u32,
    ) -> bool {
        if self.lock.locked
            || self.taskview.open
            || self.carry.drag.is_some()
            || self.carry.slide.is_some()
            || self.layer_shown(output, COVERS)
        {
            return false;
        }
        let Some(out) = self.output_by_name(output) else {
            return false;
        };
        let Some(panel) = self.space.output_geometry(&out).map(rect_of) else {
            return false;
        };
        let front = self.front_group(&out);
        let groups = self.panel_groups(&out);
        if groups.is_empty() {
            return false;
        }
        // A group goes by its oldest window's id, whatever is in front in it.
        let name = |g: &[Window]| g.iter().map(|w| window_data(w).id).min().unwrap_or(0);
        let stack: Vec<u64> = groups.iter().map(|g| name(g)).collect();
        let shown = front.first().and_then(|w| groups.iter().find(|g| g.contains(w))).map(|g| name(g));
        self.carry.recents.start(output, &stack, shown);
        let find = |id: Option<u64>| id.and_then(|id| groups.iter().find(|g| name(g) == id).cloned());
        let previous = find(self.carry.recents.to(Step::Previous, shown));
        let next = find(self.carry.recents.to(Step::Next, shown));
        debug!(output, windows = groups.len(), ?shown, "sliding along the handle");
        self.landing_forget();
        let step = panel.w + handle::SLIDE_GAP;
        let mut windows: Vec<(Window, Rect, f64)> = Vec::new();
        for (group, away) in [(Some(&front), 0.0), (previous.as_ref(), -step), (next.as_ref(), step)] {
            for w in group.into_iter().flatten() {
                if let Some(rect) = self.window_rect(w) {
                    windows.push((w.clone(), rect, away));
                }
            }
        }
        let now = Instant::now();
        for (w, rect, away) in &windows {
            let from = tuple(rect.offset(*away, 0.0));
            // Still moving (the last swipe, a drop): caught where it is.
            let spring = match self.carry.anims.get(&window_data(w).id) {
                Some(anim) => anim.rect,
                None => RectSpring::new(from, from, now, Params::SNAPPY),
            };
            let anim = Anim {
                held: true,
                only: Some(output.to_owned()),
                ..Anim::new(spring, Spring::at(1.0, now, Params::SMOOTH))
            };
            self.carry.anims.insert(window_data(w).id, anim);
        }
        let moving: Vec<&Window> = windows.iter().map(|(w, _, _)| w).collect();
        self.veil_over(&out, &moving);
        let mut track = Track::default();
        track.push(start.x, start.y, time);
        self.carry.slide = Some(Slide {
            slot,
            output: output.to_owned(),
            width: panel.w,
            start: start.x,
            offset: 0.0,
            follows: false,
            track,
            windows,
            previous,
            next,
        });
        self.slide_motion(slot, at, time);
        true
    }

    /// The finger on the handle moved; true if it was that one.
    pub fn slide_motion(&mut self, slot: u32, at: Point<f64, Logical>, time: u32) -> bool {
        let Some(slide) = self.carry.slide.as_mut().filter(|s| s.slot == slot) else {
            return false;
        };
        slide.track.push(at.x, at.y, time);
        slide.offset =
            handle::slide_offset(at.x - slide.start, slide.previous.is_some(), slide.next.is_some());
        let offset = slide.offset;
        // The first time it catches up with the finger, then it hangs on it.
        let first = !std::mem::replace(&mut slide.follows, true);
        self.slide_steer(offset, true, first.then_some(Params::SNAPPY));
        self.note_activity();
        self.queue_redraw_all();
        true
    }

    /// Everything that slides goes to `offset` from where it started, on a
    /// spring or (None) with the finger.
    fn slide_steer(&mut self, offset: f64, held: bool, params: Option<Params>) {
        let now = Instant::now();
        let crate::windrag::Carry { slide, anims, .. } = &mut self.carry;
        for (w, rect, away) in slide.iter().flat_map(|s| &s.windows) {
            if let Some(anim) = anims.get_mut(&window_data(w).id) {
                let to = tuple(rect.offset(away + offset, 0.0));
                match params {
                    Some(params) => anim.rect.steer(to, now, params),
                    None => anim.rect.follow(to, now),
                }
                anim.held = held;
            }
        }
    }

    /// The finger on the handle lifted; true if it was that one.
    pub fn slide_up(&mut self, slot: u32, time: u32) -> bool {
        let Some(slide) = self.carry.slide.as_ref().filter(|s| s.slot == slot) else {
            return false;
        };
        let (vx, _) = slide.track.velocity(time);
        let step = handle::slide_release(
            slide.offset,
            vx,
            slide.width,
            slide.previous.is_some(),
            slide.next.is_some(),
        );
        info!(output = slide.output, offset = slide.offset.round(), vx = vx.round(), ?step, "handle let go");
        self.slide_end(step);
        true
    }

    /// The windows slide on to where a step leads, or back (None).
    fn slide_end(&mut self, step: Option<Step>) {
        let Some(slide) = self.carry.slide.as_ref() else {
            return;
        };
        let way = slide.width + handle::SLIDE_GAP;
        let offset = match step {
            Some(Step::Previous) => way,
            Some(Step::Next) => -way,
            None => 0.0,
        };
        self.slide_steer(offset, false, Some(Params::SMOOTH));
        let Some(slide) = self.carry.slide.take() else {
            return;
        };
        if !self.carry.animate {
            for (w, _, _) in &slide.windows {
                self.carry.anims.remove(&window_data(w).id);
            }
        }
        let group = match step {
            Some(Step::Previous) => slide.previous,
            Some(Step::Next) => slide.next,
            None => None,
        };
        if let Some(group) = group {
            let id = group.iter().map(|w| window_data(w).id).min().unwrap_or(0);
            self.carry.recents.went(id);
            for w in &group {
                // Not restore_window: it slides in already.
                *window_data(w).minimized.borrow_mut() = false;
            }
            if self.is_lit(&slide.output) {
                self.active_output = Some(slide.output.clone());
            }
            self.raise_group(&group);
            if let Some(front) = group.first() {
                // One across both panels comes to the other one too.
                self.announce_front(front, "switched");
            }
            self.events_dirty = true;
        }
        self.queue_redraw_all();
    }

    /// The touch was cancelled: everything goes back into its place.
    pub fn gestures_cancel(&mut self) {
        self.swipe_settle("touch cancelled");
        self.slide_end(None);
        self.small_drop();
        self.carry.handle_taps.reset();
    }

    /// The gestures from the bottom edge end here and now, without a flight
    /// (a lock, a dark panel, a turn, another pose: nothing is where it
    /// was). The fingers' rest does nothing.
    pub fn gestures_drop(&mut self, why: &str) {
        self.carry.handle_taps.reset();
        self.small_drop();
        let slots: Vec<u32> =
            self.swipes.iter().filter(|(_, t)| t.swipe.edge == Edge::Bottom).map(|(s, _)| *s).collect();
        for slot in slots {
            self.swipe_forget(slot);
        }
        if self.bottom_gesture() {
            debug!(why, "a gesture from the bottom edge ends");
            self.gestures_take();
            self.events_dirty = true;
            self.queue_redraw_all();
        }
    }

    /// Take the windows out of the finger's hand: where their pictures were
    /// (global), by id.
    pub(crate) fn gestures_take(&mut self) -> HashMap<u64, Rect> {
        let now = Instant::now();
        let mut from = HashMap::new();
        if !self.bottom_gesture() {
            return from;
        }
        if let Some(drag) = self.carry.drag.take_if(|d| d.below.is_some()) {
            for m in &drag.members {
                from.insert(window_data(&m.window).id, untuple(drag.ghost.part(m.share, now).value(now)));
            }
            self.carry.gfx.forget("drag/");
        }
        if let Some(slide) = self.carry.slide.take() {
            for (w, _, away) in &slide.windows {
                let id = window_data(w).id;
                if let Some(anim) = self.carry.anims.remove(&id).filter(|_| *away == 0.0) {
                    from.insert(id, untuple(anim.rect.value(now)));
                }
            }
        }
        self.carry.veil = None;
        from
    }

    /// Forget a swipe: the rest of its touch point does nothing.
    pub fn swipe_forget(&mut self, slot: u32) {
        if let Some(timer) = self.swipes.remove(&slot).and_then(|t| t.timer) {
            self.loop_handle.remove(timer);
        }
    }

    /// A window is gone while a finger moves it: the rest of what it was
    /// carried with goes on; with nothing left the finger's rest does
    /// nothing.
    pub fn gesture_window_gone(&mut self, window: &Window) {
        if let Some(landing) = self.carry.landing.as_ref() {
            if landing.is_of(window) {
                self.landing_forget();
            }
        }
        if let Some(drag) = self.carry.drag.as_mut() {
            drag.members.retain(|m| m.window != *window);
            if let Some(front) = drag.members.first() {
                if drag.window == *window {
                    drag.window = front.window.clone();
                }
            } else {
                let slot = drag.slot;
                self.carry.drag = None;
                if let Some(touch) = self.swipes.get_mut(&slot) {
                    touch.done = true;
                }
            }
        }
        if let Some(slide) = self.carry.slide.as_mut() {
            slide.windows.retain(|(w, _, _)| w != window);
            for side in [&mut slide.previous, &mut slide.next] {
                if let Some(group) = side.as_mut() {
                    group.retain(|w| w != window);
                }
                if side.as_ref().is_some_and(|g| g.is_empty()) {
                    *side = None;
                }
            }
        }
    }
}
