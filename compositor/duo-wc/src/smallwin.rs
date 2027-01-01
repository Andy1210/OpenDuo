//! Small windows live ([`crate::small`] has the geometry): which windows
//! are, their size and place, the fingers on their frames, how they are
//! drawn.
//!
//! A small window stays a window like any other (a card in the overview, a
//! dot in the dock), with a [`Frame`] in its data. What asks for "the
//! window on this panel" does not mean it ([`DuoWc::topmost_on`]): the
//! panel under it shows home, a split or an app as without it, and a swipe
//! up leaves it where it is. It lies in front of the others by its place in
//! the stacking (`Z_SMALL`).
//!
//! Its picture is scaled by its [`crate::dialog::Fit`], so its touches and
//! popups are mapped as a scaled window's are.

use smithay::backend::renderer::element::surface::{
    render_elements_from_surface_tree, WaylandSurfaceRenderElement,
};
use smithay::backend::renderer::element::utils::{CropRenderElement, RescaleRenderElement};
use smithay::backend::renderer::element::Kind;
use smithay::backend::renderer::gles::GlesRenderer;
use smithay::desktop::space::SpaceElement;
use smithay::desktop::{PopupManager, Window, WindowSurfaceType};
use smithay::output::Output;
use smithay::reexports::wayland_protocols::xdg::shell::server::xdg_toplevel;
use smithay::utils::{Logical, Physical, Point, Rectangle, Scale};
use smithay::wayland::seat::WaylandFocus as _;
use tracing::{debug, info};

use crate::handle::Track;
use crate::icons::Icon;
use crate::overview::Rect;
use crate::render::Element;
use crate::small::{self, Frame, Part, Rest, Side};
use crate::spring::{Params, RectSpring, Spring};
use crate::state::{window_data, DuoWc, Placement};
use crate::windrag::{rect_of, tuple, Anim};

/// Where the small windows are in the stacking (an ordinary window: 30),
const Z_SMALL: u8 = 40;
/// and their dialogs.
const Z_DIALOG: u8 = 41;
const Z_WINDOW: u8 = 30;

/// Two taps on a bar this close (ms) make it fill its panel.
const DOUBLE_TAP: u32 = 350;
/// A finger that moved less has tapped.
const TAP_SLOP: f64 = 8.0;
/// Dragged to the hinge at least this far and lifted this close to it (the
/// glass ends there), a window goes over to the other panel; a finger coming
/// down as close there within this time (ms) goes on with it.
const HINGE_WAY: f64 = 30.0;
const HINGE_NEAR: f64 = 70.0;
const HINGE_TIME: u32 = 700;
/// And at most this far along the hinge from where the other one is.
const HINGE_ALONG: f64 = 120.0;

/// A finger on a frame.
struct Hold {
    slot: u32,
    output: String,
    window: u64,
    part: Part,
    /// The tab of one tucked away.
    tab: bool,
    from: (f64, f64),
    start: Rect,
    moved: bool,
    track: Track,
}

/// The small windows' fingers and keyboard.
#[derive(Default)]
pub struct Small {
    hold: Option<Hold>,
    /// The one that has the keyboard.
    focus: Option<u64>,
    /// The last tap on a bar.
    tap: Option<(u64, u32)>,
    /// Gone over the hinge: the window, the panel it left, when.
    over: Option<(u64, String, u32)>,
}

/// Whether a window is a small one now (in full screen it is not).
pub fn floats(window: &Window) -> bool {
    let data = window_data(window);
    data.small.borrow().is_some() && !*data.fullscreen.borrow()
}

/// Whether it is tucked away.
fn tucked(window: &Window) -> Option<Side> {
    window_data(window).small.borrow().as_ref().and_then(|f| f.tucked)
}

impl DuoWc {
    /// Whether a window is a small one on the phone's panels.
    pub fn is_small(&self, window: &Window) -> bool {
        floats(window) && !self.on_desk(window)
    }

    /// The small window that has the keyboard.
    pub fn small_focused(&self) -> Option<Window> {
        self.window_by_id(self.small.focus?)
            .filter(|w| self.is_small(w) && !self.is_minimized(w) && tucked(w).is_none())
    }

    /// A window was brought to the front: the keyboard is a small one's or
    /// the panel's.
    pub fn small_raised(&mut self, window: Option<&Window>) {
        self.small.focus = window.filter(|w| self.is_small(w)).map(|w| window_data(w).id);
    }

    /// A panel's corner (global) and its room for small windows (global).
    fn small_panel(&self, name: &str) -> Option<((f64, f64), Rect)> {
        let output = self.output_by_name(name)?;
        let g = self.space.output_geometry(&output)?;
        let mut zone = self.window_zone(&output);
        zone.loc += g.loc;
        Some(((g.loc.x as f64, g.loc.y as f64), rect_of(zone)))
    }

    fn small_home(&self, window: &Window) -> Option<String> {
        match &*window_data(window).placement.borrow() {
            Placement::Output(name) => Some(name.clone()),
            Placement::Span => self.active_output().map(|o| o.name()),
        }
    }

    /// The panels in use with their rooms (global).
    fn small_panels(&self) -> Vec<(String, Rect)> {
        self.layout_order()
            .into_iter()
            .map(|o| o.name())
            .filter(|n| self.pose.in_use(n) && self.is_lit(n) && !crate::extout::is_external(n))
            .filter_map(|n| Some((n.clone(), self.small_panel(&n)?.1)))
            .collect()
    }

    /// The room they move in: every panel in use, as one.
    fn small_room(&self) -> Option<Rect> {
        self.small_panels().into_iter().map(|(_, r)| r).reduce(|a, b| {
            let (x, y) = (a.x.min(b.x), a.y.min(b.y));
            Rect::new(x, y, (a.x + a.w).max(b.x + b.w) - x, (a.y + a.h).max(b.y + b.h) - y)
        })
    }

    /// A small window's frame as it lies now (global), clear of the
    /// on-screen keyboard.
    pub fn small_frame(&self, window: &Window) -> Option<Rect> {
        if !self.is_small(window) {
            return None;
        }
        let name = self.small_home(window)?;
        let (corner, own) = self.small_panel(&name)?;
        let rect = window_data(window).small.borrow().as_ref()?.rect.offset(corner.0, corner.1);
        if self.small.hold.as_ref().is_some_and(|h| h.window == window_data(window).id) {
            return Some(rect);
        }
        // Across the hinge it may lie; up and down it is its panel's.
        let all = self.small_room().unwrap_or(own);
        let room = Rect::new(all.x.min(own.x), own.y, all.w.max(own.w), own.h);
        Some(small::kept(rect, room))
    }

    fn small_set_rect(&mut self, window: &Window, rect: Rect) {
        // It is the panel's its middle is on (the hinge: the nearer one's).
        let (cx, cy) = (rect.x + rect.w / 2.0, rect.y + rect.h / 2.0);
        let far = |r: &Rect| {
            let dx = (r.x - cx).max(cx - r.x - r.w).max(0.0);
            let dy = (r.y - cy).max(cy - r.y - r.h).max(0.0);
            dx.hypot(dy)
        };
        let home =
            self.small_panels().into_iter().min_by(|a, b| far(&a.1).total_cmp(&far(&b.1))).map(|p| p.0);
        let Some(home) = home.or_else(|| self.small_home(window)) else {
            return;
        };
        let Some((corner, _)) = self.small_panel(&home) else {
            return;
        };
        let data = window_data(window);
        let placement = Placement::Output(home);
        if *data.placement.borrow() != placement {
            *data.placement.borrow_mut() = placement;
            *data.saved.borrow_mut() = None;
            self.events_dirty = true;
        }
        if let Some(frame) = data.small.borrow_mut().as_mut() {
            frame.rect = rect.offset(-corner.0, -corner.1);
        }
        self.place(window);
        self.queue_redraw_all();
    }

    /// Make a window a small one (true), or let it fill its panel again.
    pub fn small_window(&mut self, window: &Window, on: bool) -> anyhow::Result<()> {
        self.small_window_from(window, on, None)
    }

    /// Whether a window may be a small one.
    pub fn can_be_small(&self, window: &Window) -> bool {
        !(self.laptop_on()
            || self.on_desk(window)
            || self.is_dialog(window)
            || crate::android::is_waydroid(crate::state::app_id_and_title(window).0.as_deref()))
    }

    /// Where a window made small on the panel `name` now would open (global).
    pub fn small_opening(&self, name: &str) -> Option<Rect> {
        let (_, room) = self.small_panel(name)?;
        let others = self.space.elements().filter(|w| self.is_small(w)).count();
        Some(small::opening(room, others))
    }

    /// Full screen for a window whose app does not offer it (the app menu):
    /// its panel, or both, without the bar. Out again by the same entry, or by
    /// a swipe down from the top edge ([`DuoWc::full_screen_leave`]).
    pub fn full_screen(&mut self, window: &Window, on: bool) -> anyhow::Result<()> {
        if on && (self.is_dialog(window) || self.on_desk(window)) {
            anyhow::bail!("no full screen for a dialog, or on a desk");
        }
        if on {
            self.small_end(window);
            self.restore_window(window);
        }
        let data = window_data(window);
        info!(id = data.id, on, "full screen asked for");
        *data.fullscreen.borrow_mut() = on;
        data.full_asked.set(on);
        self.place_all();
        if on {
            self.activate_window(window);
        }
        self.events_dirty = true;
        self.queue_redraw_all();
        Ok(())
    }

    /// The window in front of `output` leaves the full screen asked for it
    /// (not one its app went into by itself: a video, a game); true if so.
    pub fn full_screen_leave(&mut self, output: &str) -> bool {
        let Some(window) = self.output_by_name(output).and_then(|o| self.topmost_on(&o)) else {
            return false;
        };
        let data = window_data(&window);
        let asked = data.full_asked.get() && *data.fullscreen.borrow();
        asked && self.full_screen(&window, false).is_ok()
    }

    /// The same from its card in the overview, whose picture is at `card`.
    pub fn small_window_from(&mut self, window: &Window, on: bool, card: Option<Rect>) -> anyhow::Result<()> {
        if on == self.is_small(window) {
            if on {
                self.activate_window(window);
            }
            return Ok(());
        }
        let from = self.window_rect(window);
        let id = window_data(window).id;
        if !on {
            self.small_end(window);
            self.place_all();
            self.activate_window(window);
        } else {
            if !self.can_be_small(window) {
                anyhow::bail!("no small windows for Android apps, dialogs and on a desk");
            }
            let name = self.small_home(window).unwrap_or_default();
            let (corner, room) =
                self.small_panel(&name).ok_or_else(|| anyhow::anyhow!("no panel for a small window"))?;
            self.overview_close("a small window");
            *window_data(window).fullscreen.borrow_mut() = false;
            // Alone: out of its split, off the other panel.
            self.set_placement(window, Placement::Output(name));
            let others: Vec<Window> =
                self.space.elements().filter(|w| *w != window && self.is_small(w)).cloned().collect();
            if let (true, Some(oldest)) = (others.len() >= small::MOST, others.first()) {
                info!(id = window_data(oldest).id, "too many small windows: the oldest one goes home");
                self.small_end(oldest);
                *window_data(oldest).minimized.borrow_mut() = true;
                self.place(oldest);
            }
            let rect = small::opening(room, others.len()).offset(-corner.0, -corner.1);
            *window_data(window).small.borrow_mut() = Some(Frame { rect, least: (0.0, 0.0), tucked: None });
            self.place(window);
            self.activate_window(window);
        }
        info!(id, small = on, "small window");
        if card.is_some() {
            self.carry.anims.remove(&id);
        }
        if let Some(from) = card.or(from) {
            self.animate_from(window, from, 1.0, 1.0, Params::SNAPPY);
        }
        self.events_dirty = true;
        self.queue_redraw_all();
        Ok(())
    }

    /// A window is no small one any more; it was (true). The caller places it.
    pub fn small_end(&mut self, window: &Window) -> bool {
        let data = window_data(window);
        if data.small.borrow_mut().take().is_none() {
            return false;
        }
        *data.fit.borrow_mut() = None;
        *data.fit_from.borrow_mut() = None;
        if self.small.focus == Some(data.id) {
            self.small.focus = None;
        }
        self.events_dirty = true;
        true
    }

    /// state::place of any window: where it lies in the stacking as it is
    /// now. A small one is in front of the others, its dialogs in front of
    /// it; in full screen or on a desk it is a window like any other.
    pub fn small_stack(&mut self, window: &Window) {
        if !self.small_stack_one(window) {
            return;
        }
        let dialogs: Vec<Window> = self
            .space
            .elements()
            .filter(|w| *w != window && self.is_dialog(w) && self.root_window(w) == *window)
            .cloned()
            .collect();
        for dialog in &dialogs {
            self.small_stack_one(dialog);
        }
    }

    /// True if it lies elsewhere now: in front of its new neighbours.
    fn small_stack_one(&mut self, window: &Window) -> bool {
        let z = if self.is_small(window) {
            Z_SMALL
        } else if self.is_dialog(window) && self.is_small(&self.root_window(window)) {
            Z_DIALOG
        } else {
            Z_WINDOW
        };
        if SpaceElement::z_index(window) == z {
            return false;
        }
        window.override_z_index(z);
        // The space sorts when one is raised, not by itself.
        self.space.raise_element(window, false);
        true
    }

    /// state::place of a small window: false, it is none.
    pub fn small_place(&mut self, window: &Window) -> bool {
        let Some(rect) = self.small_frame(window) else {
            return false;
        };
        let least = window_data(window).small.borrow().as_ref().map(|f| f.least).unwrap_or((0.0, 0.0));
        let content = small::content(rect);
        let (size, factor) = small::client(content, least, !window.is_x11());
        let at = (content.x.round() as i32, content.y.round() as i32);
        *window_data(window).fit.borrow_mut() = Some(crate::dialog::Fit { at, factor });
        if let Some(toplevel) = window.toplevel() {
            toplevel.with_pending_state(|state| {
                state.size = Some(size.into());
                state.states.unset(xdg_toplevel::State::Fullscreen);
                // Tiled on every edge, not maximized: no shadow, no corners
                // of its own.
                state.states.set(xdg_toplevel::State::Maximized);
            });
            if toplevel.is_initial_configure_sent() {
                toplevel.send_pending_configure();
            }
        }
        if self.space.element_location(window) != Some(at.into()) {
            self.relocate(window, at.into());
        }
        self.x11_configure(window, Some(size.into()), Some((false, false)));
        true
    }

    /// It drew: an app that will not be as narrow or as low as asked is
    /// scaled down further.
    pub fn small_refit(&mut self, window: &Window) {
        let g = window.geometry().size;
        if window.is_x11() || !crate::state::drew_as_asked(window) {
            return;
        }
        let asked = window.toplevel().and_then(|t| t.with_pending_state(|s| s.size));
        let (wider, taller) = asked.map_or((false, false), |s| (g.w > s.w + 1, g.h > s.h + 1));
        if wider || taller {
            if let Some(frame) = window_data(window).small.borrow_mut().as_mut() {
                if wider {
                    frame.least.0 = g.w as f64;
                }
                if taller {
                    frame.least.1 = g.h as f64;
                }
            }
            debug!(
                id = window_data(window).id,
                w = g.w,
                h = g.h,
                "small window: the app will not be smaller"
            );
            self.place(window);
        }
    }

    /// Whether a window shows somewhere a finger can reach it.
    pub fn small_hidden(&self, window: &Window) -> bool {
        self.is_small(window) && tucked(window).is_some()
    }

    fn small_reachable(&self, output: &str) -> bool {
        !self.lock.locked
            && self.ambient.is_none()
            && !self.taskview.open
            && !self.layer_shown(output, crate::swipeup::COVERS)
    }

    /// The small window whose frame or tab is at a point, front first.
    fn small_at(&self, at: Point<f64, Logical>) -> Option<(Window, Part, bool)> {
        let room = self.small_room()?;
        for w in self.space.elements().rev().filter(|w| !self.is_minimized(w)) {
            let Some(rect) = self.small_frame(w) else {
                // A dialog in front of the small windows, or they are none there.
                if self.window_hit(w, at).is_some() {
                    return None;
                }
                continue;
            };
            if let Some(side) = tucked(w) {
                if small::on_tab(small::tab(rect, side, room), at.x, at.y) {
                    return Some((w.clone(), Part::Bar, true));
                }
                continue;
            }
            if self.popup_hit(w, at) {
                return None;
            }
            if let Some(part) = small::part_at(rect, at.x, at.y) {
                return Some((w.clone(), part, false));
            }
        }
        None
    }

    /// Whether a menu of a window is at a point (it may lie over the frame).
    fn popup_hit(&self, window: &Window, at: Point<f64, Logical>) -> bool {
        let Some(loc) = self.space.element_location(window) else {
            return false;
        };
        let client = match self.scaled_fit(window) {
            Some(fit) => crate::dialog::to_client(&fit, (at.x, at.y)).into(),
            None => at,
        };
        let loc = (loc - window.geometry().loc).to_f64();
        window.surface_under(client - loc, WindowSurfaceType::POPUP).is_some()
    }

    /// Whether a finger or the pen there takes a small window's frame.
    pub fn on_small_frame(&self, output: &str, at: Point<f64, Logical>) -> bool {
        self.small_reachable(output)
            && self.small_at(at).is_some_and(|(_, part, _)| part != Part::App)
            && !self.output_by_name(output).is_some_and(|o| self.front_under(&o, at).is_some())
    }

    /// A finger goes down: a frame's (true) or not.
    pub fn small_down(&mut self, slot: u32, output: &str, at: Point<f64, Logical>, time: u32) -> bool {
        if self.small_finger_over(slot, output, at, time) {
            return true;
        }
        if self.small.hold.is_some() || !self.small_reachable(output) {
            return false;
        }
        let from = (at.x, at.y);
        let mut track = Track::default();
        track.push(at.x, at.y, time);
        // On with one let go at the hinge.
        if let Some((id, left, when)) = self.small.over.take() {
            let near = self.small_hinge_far(at).is_some_and(|d| d <= HINGE_NEAR);
            if near && left != output && time.wrapping_sub(when) <= HINGE_TIME {
                // From where it landed: it is ahead of the finger.
                if let Some(start) = self.window_by_id(id).and_then(|w| self.small_frame(&w)) {
                    debug!(id, "small window: the finger goes on across the hinge");
                    self.small.hold = Some(Hold {
                        slot,
                        output: output.to_owned(),
                        window: id,
                        part: Part::Bar,
                        tab: false,
                        from,
                        start,
                        moved: true,
                        track,
                    });
                    return true;
                }
            }
        }
        if !self.on_small_frame(output, at) {
            return false;
        }
        let Some((window, part, tab)) = self.small_at(at) else {
            return false;
        };
        let Some(start) = self.small_frame(&window) else {
            return false;
        };
        let id = window_data(&window).id;
        debug!(id, ?part, tab, "finger on a small window's frame");
        if !tab {
            self.active_output = Some(output.to_owned());
            self.raise_window(&window, true);
            self.refresh_keyboard_focus();
        }
        self.carry.anims.remove(&id);
        self.small.hold = Some(Hold {
            slot,
            output: output.to_owned(),
            window: id,
            part,
            tab,
            from,
            start,
            moved: false,
            track,
        });
        self.queue_redraw_all();
        true
    }

    /// Its app asks to be moved (a finger on its own title bar).
    pub fn small_grab(&mut self, slot: u32, window: &Window, at: Point<f64, Logical>, output: &str) {
        let Some(start) = self.small_frame(window).filter(|_| self.small.hold.is_none()) else {
            return;
        };
        self.small.hold = Some(Hold {
            slot,
            output: output.to_owned(),
            window: window_data(window).id,
            part: Part::Bar,
            tab: false,
            from: (at.x, at.y),
            start,
            moved: true,
            track: Track::default(),
        });
    }

    /// How far a point is from the hinge, if two panels are in use.
    fn small_hinge_far(&self, at: Point<f64, Logical>) -> Option<f64> {
        let rects: Vec<Rect> = self.snap_panels(u64::MAX).iter().map(|p| p.rect).collect();
        crate::snap::hinge(&rects).map(|h| h.distance(at.x, at.y))
    }

    /// The panel of the finger on a frame.
    pub fn small_finger(&self, slot: u32) -> Option<String> {
        self.small.hold.as_ref().filter(|h| h.slot == slot).map(|h| h.output.clone())
    }

    /// The finger on a frame moves.
    pub fn small_motion(&mut self, slot: u32, at: Point<f64, Logical>, time: u32) {
        let Some(hold) = self.small.hold.as_mut().filter(|h| h.slot == slot) else {
            return;
        };
        hold.track.push(at.x, at.y, time);
        let (dx, dy) = (at.x - hold.from.0, at.y - hold.from.1);
        hold.moved |= dx.hypot(dy) >= TAP_SLOP;
        if !hold.moved || hold.tab {
            return;
        }
        let (start, part, id) = (hold.start, hold.part, hold.window);
        let (Some(window), Some(room)) = (self.window_by_id(id), self.small_room()) else {
            return;
        };
        match part {
            Part::Bar => self.small_set_rect(&window, small::dragged(start, dx, dy, room)),
            Part::Grip => self.small_set_rect(&window, small::resized(start, dx, dy, room)),
            _ => {}
        }
        // Still on its way from the other panel: it catches up.
        if self.carry.anims.contains_key(&id) {
            self.animate_from(&window, start, 1.0, 1.0, Params::SNAPPY);
        }
    }

    /// The finger on a frame lifts.
    pub fn small_up(&mut self, slot: u32, time: u32) -> bool {
        let Some(hold) = self.small.hold.take_if(|h| h.slot == slot) else {
            return false;
        };
        let Some(window) = self.window_by_id(hold.window) else {
            return true;
        };
        self.queue_redraw_all();
        if hold.tab {
            self.small_untuck(&window);
            return true;
        }
        match hold.part {
            Part::Close if !hold.moved => {
                info!(id = hold.window, "small window: closed by its button");
                self.close_window(&window);
            }
            Part::Full if !hold.moved => self.small_fill(&window),
            Part::Bar if !hold.moved => {
                let twice = self
                    .small
                    .tap
                    .take()
                    .is_some_and(|(id, at)| id == hold.window && time.wrapping_sub(at) <= DOUBLE_TAP);
                if twice {
                    self.small_fill(&window);
                } else {
                    self.small.tap = Some((hold.window, time));
                }
            }
            Part::Bar => self.small_let_go(&window, &hold, time),
            Part::Grip => self.place(&window),
            _ => {}
        }
        true
    }

    /// It fills its panel again.
    pub(crate) fn small_fill(&mut self, window: &Window) {
        if let Err(err) = self.small_window(window, false) {
            debug!(?err, "small window stays small");
        }
    }

    fn small_let_go(&mut self, window: &Window, hold: &Hold, time: u32) {
        let (Some(room), Some((corner, _))) =
            (self.small_room(), self.small_home(window).and_then(|n| self.small_panel(&n)))
        else {
            return;
        };
        let Some(rect) =
            window_data(window).small.borrow().as_ref().map(|f| f.rect.offset(corner.0, corner.1))
        else {
            return;
        };
        let velocity = hold.track.velocity(time);
        if let Some(next) = self.small_across(hold, velocity) {
            debug!(id = hold.window, "small window: over the hinge");
            let inner = Rect::new(next.x + 10.0, next.y, next.w - 20.0, next.h);
            self.small_set_rect(window, small::kept(rect, inner));
            self.small_fly(window, rect);
            self.small.over = Some((hold.window, hold.output.clone(), time));
            self.place_osk();
            return;
        }
        let vx = velocity.0;
        let panels = self.small_panels();
        // Side by side only: stacked ones share their side edges.
        let beside = panels.windows(2).all(|p| p[0].1.x + p[0].1.w <= p[1].1.x);
        let rooms: Vec<Rect> = panels.iter().filter(|_| beside).map(|p| p.1).collect();
        match small::let_go(hold.start, rect, vx, room, &rooms) {
            Rest::Tuck(side) => self.small_tuck(window, side, rect),
            Rest::At(to) => {
                self.small_set_rect(window, to);
                self.small_fly(window, rect);
                // The keyboard goes along to its panel.
                self.place_osk();
            }
        }
    }

    /// The finger of a frame slid over the hinge: a new one on the other panel
    /// while the first is still down at its edge. The drag goes on with it.
    fn small_finger_over(&mut self, slot: u32, output: &str, at: Point<f64, Logical>, time: u32) -> bool {
        let Some(hold) = self.small.hold.as_ref().filter(|h| !h.tab && h.moved && h.output != output) else {
            return false;
        };
        let last = hold.track.last().unwrap_or(hold.from);
        let near = |p: (f64, f64)| self.small_hinge_far(p.into()).is_some_and(|d| d <= HINGE_NEAR);
        if !near(last) || !near((at.x, at.y)) || (last.1 - at.y).abs() > HINGE_ALONG {
            return false;
        }
        let id = hold.window;
        let Some(start) = self.window_by_id(id).and_then(|w| self.small_frame(&w)) else {
            return false;
        };
        // What the finger went on by in the gap.
        let (dx, dy) = (at.x - last.0, at.y - last.1);
        if let Some(hold) = self.small.hold.as_mut() {
            debug!(id, "small window: the finger slid over the hinge");
            self.carry.ignored.insert(hold.slot);
            hold.slot = slot;
            hold.output = output.to_owned();
            hold.from = (at.x - dx, at.y - dy);
            hold.start = start;
            hold.track = Track::default();
        }
        self.small_motion(slot, at, time);
        true
    }

    /// The room of the panel a window goes over to: the finger took it to the
    /// hinge and did not turn back.
    fn small_across(&self, hold: &Hold, velocity: (f64, f64)) -> Option<Rect> {
        let last = hold.track.last()?;
        let far = |x: f64, y: f64| self.small_hinge_far((x, y).into());
        let (from, now) = (far(hold.from.0, hold.from.1)?, far(last.0, last.1)?);
        let soon = far(last.0 + velocity.0 * 0.05, last.1 + velocity.1 * 0.05)?;
        if now > HINGE_NEAR || from - now < HINGE_WAY || soon > now + 5.0 {
            return None;
        }
        self.small_panels().into_iter().find(|(n, _)| *n != hold.output).map(|(_, r)| r)
    }

    /// From the frame `from` to where it lies now.
    fn small_fly(&mut self, window: &Window, from: Rect) {
        if self.small_frame(window).is_some_and(|to| (to.x - from.x).hypot(to.y - from.y) > 1.0) {
            self.animate_from(window, small::content(from), 1.0, 1.0, Params::SNAPPY);
        }
    }

    fn small_tuck(&mut self, window: &Window, side: Side, from: Rect) {
        let id = window_data(window).id;
        info!(id, ?side, "small window tucked away");
        let Some(room) = self.small_room() else {
            return;
        };
        self.small_set_rect(window, small::kept(from, room));
        if let Some(frame) = window_data(window).small.borrow_mut().as_mut() {
            frame.tucked = Some(side);
        }
        if self.carry.animate {
            let now = std::time::Instant::now();
            let from = small::content(from);
            let away = match side {
                Side::Left => room.x - from.w,
                Side::Right => room.x + room.w,
            };
            let to = Rect::new(away, from.y, from.w, from.h);
            let rect = RectSpring::new(tuple(from), tuple(to), now, Params::SMOOTH);
            let alpha = Spring::new(1.0, 0.0, now, Params::SMOOTH);
            self.carry.anims.insert(id, Anim { leaving: true, ..Anim::new(rect, alpha) });
        }
        self.small.focus = None;
        self.refresh_keyboard_focus();
        self.events_dirty = true;
        self.queue_redraw_all();
    }

    /// One tucked away comes back.
    pub fn small_untuck(&mut self, window: &Window) {
        let side = window_data(window).small.borrow_mut().as_mut().and_then(|f| f.tucked.take());
        let (Some(side), Some(room)) = (side, self.small_room()) else {
            return;
        };
        self.place(window);
        if let Some(rect) = self.small_frame(window) {
            let c = small::content(rect);
            let x = if side == Side::Left { room.x - c.w } else { room.x + room.w };
            self.animate_from(window, Rect::new(x, c.y, c.w, c.h), 0.3, 1.0, Params::SNAPPY);
        }
        self.raise_window(window, true);
        self.refresh_keyboard_focus();
        self.queue_redraw_all();
        self.events_dirty = true;
    }

    /// It is activated: it comes out first.
    pub fn small_untuck_flag(&mut self, window: &Window) {
        if self.small_hidden(window) {
            self.small_untuck(window);
        }
    }

    /// The fingers on frames end where they are (a lock, a turn, a cancel).
    pub fn small_drop(&mut self) {
        self.small.over = None;
        self.small.tap = None;
        if let Some(hold) = self.small.hold.take() {
            if let Some(window) = self.window_by_id(hold.window) {
                self.place(&window);
            }
            self.queue_redraw_all();
        }
    }

    /// The tabs of the ones tucked away on an output (its frame).
    pub fn small_tabs(&self, output: &Output) -> Vec<(u64, Rect, Side)> {
        let (Some(g), Some(room)) = (self.space.output_geometry(output), self.small_room()) else {
            return Vec::new();
        };
        let panel = rect_of(g);
        self.space
            .elements()
            .filter(|w| !self.is_minimized(w))
            .filter_map(|w| {
                let side = tucked(w)?;
                let tab = small::tab(self.small_frame(w)?, side, room);
                tab.overlaps(panel).then(|| (window_data(w).id, tab.offset(-panel.x, -panel.y), side))
            })
            .collect()
    }
}

fn faded(c: [f32; 4], alpha: f32) -> [f32; 4] {
    c.map(|v| v * alpha)
}

/// A small window on an output, front first: its popups, the frame's marks,
/// the app, the frame. `content`: where the app's picture is (the output's
/// frame).
pub fn elements(
    renderer: &mut GlesRenderer,
    gfx: &mut crate::fx::Gfx,
    window: &Window,
    content: Rect,
    alpha: f32,
    output: &str,
    scale: f64,
) -> Vec<Element> {
    let mut out = Vec::new();
    let id = window_data(window).id;
    let Some(surface) = window.wl_surface().map(|s| s.into_owned()) else {
        return out;
    };
    let g = window.geometry();
    if g.size.w <= 0 || g.size.h <= 0 {
        return out;
    }
    let frame = small::around(content);
    let phys = |r: Rect| -> Rectangle<i32, Physical> {
        let (x0, y0) = ((r.x * scale).round() as i32, (r.y * scale).round() as i32);
        let (x1, y1) = (((r.x + r.w) * scale).round() as i32, ((r.y + r.h) * scale).round() as i32);
        Rectangle::new((x0, y0).into(), (x1 - x0, y1 - y0).into())
    };
    let factor = content.w / g.size.w as f64;
    let origin = phys(content).loc;
    let s = Scale::from(scale);
    let everywhere = Rectangle::new((-20000, -20000).into(), (40000, 40000).into());
    for (popup, at) in PopupManager::popups_for_surface(&surface) {
        let offset: Point<i32, Physical> = (at - popup.geometry().loc).to_physical_precise_round(s);
        let own: Vec<WaylandSurfaceRenderElement<GlesRenderer>> = render_elements_from_surface_tree(
            renderer,
            popup.wl_surface(),
            origin + offset,
            s,
            alpha,
            Kind::Unspecified,
        );
        out.extend(own.into_iter().filter_map(|e| {
            let scaled = RescaleRenderElement::from_element(e, origin, factor);
            CropRenderElement::from_element(scaled, s, everywhere).map(Element::Thumb)
        }));
    }
    // The bar's buttons and the pill between them, the grip on its corner.
    let (close, full) = small::buttons(frame);
    out.extend(gfx.icon(renderer, Icon::Close, close, scale, alpha));
    out.extend(gfx.icon(renderer, Icon::Full, full, scale, alpha));
    out.extend(gfx.icon(renderer, Icon::Resize, small::grip(frame), scale, alpha));
    let ink = crate::look::veil(0.45);
    let pill = Rect::new(frame.x + frame.w / 2.0 - 20.0, frame.y + small::BAR / 2.0 - 2.0, 40.0, 4.0);
    let plain = |rect: Rect, radius: f64, fill: [f32; 4]| crate::fx::RoundedBox {
        rect,
        radius,
        fill: faded(fill, alpha),
        edge: [0.0; 4],
        border: 0.0,
        soft: 0.0,
        invert: false,
    };
    out.push(gfx.rounded(renderer, &format!("small/{output}/pill/{id}"), plain(pill, 2.0, ink), scale));
    out.push(gfx.rounded(
        renderer,
        &format!("small/{output}/line/{id}"),
        crate::fx::RoundedBox {
            edge: faded(crate::look::veil(0.18), alpha),
            border: 1.0,
            ..plain(frame, small::RADIUS, [0.0; 4])
        },
        scale,
    ));
    // The app: cut to its part, rounded with the frame's corners.
    let own: Vec<WaylandSurfaceRenderElement<GlesRenderer>> = render_elements_from_surface_tree(
        renderer,
        &surface,
        origin - g.loc.to_physical_precise_round(s),
        s,
        alpha,
        Kind::Unspecified,
    );
    for e in own {
        out.extend(gfx.surface_in(
            renderer,
            e,
            (origin, Scale::from(factor)),
            phys(content),
            phys(frame),
            small::RADIUS,
            scale,
        ));
    }
    out.push(gfx.rounded(
        renderer,
        &format!("small/{output}/frame/{id}"),
        plain(frame, small::RADIUS, crate::look::raised(0.10)),
        scale,
    ));
    let shadow = crate::fx::carry_shadow(frame, small::RADIUS, alpha as f64);
    out.push(gfx.rounded(renderer, &format!("small/{output}/shadow/{id}"), shadow, scale));
    out
}

/// The tab of one tucked away.
pub fn tab_elements(
    renderer: &mut GlesRenderer,
    gfx: &mut crate::fx::Gfx,
    (id, tab, side): (u64, Rect, Side),
    output: &str,
    scale: f64,
) -> Vec<Element> {
    // Its outer half is beyond the edge: rounded on the inner side only.
    let wide = match side {
        Side::Left => Rect::new(tab.x - tab.w, tab.y, tab.w * 2.0, tab.h),
        Side::Right => Rect::new(tab.x, tab.y, tab.w * 2.0, tab.h),
    };
    let x = if side == Side::Left { tab.x + tab.w - 9.0 } else { tab.x + 5.0 };
    let bar = Rect::new(x, tab.y + tab.h / 2.0 - 16.0, 4.0, 32.0);
    let plain = |rect: Rect, radius: f64, fill: [f32; 4]| crate::fx::RoundedBox {
        rect,
        radius,
        fill,
        edge: [0.0; 4],
        border: 0.0,
        soft: 0.0,
        invert: false,
    };
    let frame = crate::fx::RoundedBox {
        edge: crate::look::veil(0.18),
        border: 1.0,
        ..plain(wide, 14.0, crate::look::raised(0.10))
    };
    vec![
        gfx.rounded(
            renderer,
            &format!("small/{output}/tabbar/{id}"),
            plain(bar, 2.0, crate::look::accent()),
            scale,
        ),
        gfx.rounded(renderer, &format!("small/{output}/tab/{id}"), frame, scale),
        gfx.rounded(
            renderer,
            &format!("small/{output}/tabshadow/{id}"),
            crate::fx::carry_shadow(wide, 14.0, 1.0),
            scale,
        ),
    ]
}
