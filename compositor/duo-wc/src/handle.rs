//! The handle at the bottom of a panel, and what a finger does with the
//! window it carries up from there: the decisions, without anything live
//! ([`crate::swipeup`] does them).
//!
//! **The handle** is a slim rounded bar at the bottom middle of each lit
//! panel ([`bar`]), drawn over the apps so that the swipe up can be seen to
//! exist. It is light with a dark outline: one of the two stands out on any
//! background ([`contrast`]). It is not shown in full screen, on the lock and
//! ambient screens, or on a desk ([`Shows`]).
//!
//! **A swipe up from the bottom edge** ([`crate::gesture`] recognises it)
//! takes the panel's window along: it shrinks ([`carry_scale`]) and moves
//! under the finger. What letting go means is decided on the lift
//! ([`release`]), from where the finger is, where it has been and how fast
//! it goes ([`Track`]):
//!
//! | let go | outcome |
//! | --- | --- |
//! | at the hinge, on the span pad | [`Release::Throw`]: the other panel, both panels |
//! | under [`SMALL`], or on the way back | [`Release::Back`]: into its place |
//! | a flick towards the other panel | [`Release::Throw`]: the other panel |
//! | far ([`crate::gesture::LONG_SWIPE_SHARE`]) or fast upwards | [`Release::Long`]: home |
//! | else | [`Release::Short`]: into its place, the dock peeks |
//!
//! (Standing still opens the overview before any of these: [`may_hold`].)
//!
//! **A swipe along the handle** goes to the window used before or after on
//! that panel ([`Recents`], [`slide_release`]).
//!
//! Positions are logical px in the global space as the panels read, times
//! the input events' milliseconds, speeds logical px a second. Pure: no
//! Smithay types.

use crate::gesture::{Area, LONG_SWIPE_SHARE};
use crate::overview::Rect;
use crate::snap::{self, Hinge, Target};

/// The bar's width.
pub const BAR_W: f64 = 120.0;
/// Its height, the outline included.
pub const BAR_H: f64 = 7.0;
/// How far its lower side is from the panel's bottom edge.
pub const BAR_BOTTOM: f64 = 5.0;
/// The outline's width.
pub const BAR_BORDER: f64 = 1.25;
/// The bar's colour and its outline's (straight RGB, and how opaque).
pub const BAR_FILL: ([f32; 4], f32) = ([1.0, 1.0, 1.0, 1.0], 0.92);
/// See [`BAR_FILL`].
pub const BAR_EDGE: ([f32; 4], f32) = ([0.0, 0.0, 0.0, 1.0], 0.60);
/// How far beside the bar a finger still means it.
pub const GRIP_SIDE: f64 = 24.0;

/// Less than this is no swipe up when it is let go: the window goes back
/// and nothing else happens.
pub const SMALL: f64 = 24.0;
/// A swipe up leaves the window alone so far, however fast, and brings the
/// dock up; from here on the window goes with the finger. Let go before, the
/// dock stays out: this much must be easy to hit with a quick thumb.
pub const LIFT: f64 = 130.0;
/// One that goes this far sideways means the window before that.
const LIFT_SIDEWAYS: f64 = 60.0;

/// Less than this up, the finger at the hinge throws nothing across yet.
const THROW_MIN: f64 = 48.0;

/// Let go this fast upwards (px/s) is home, however short ...
pub const FAST_UP: f64 = 1100.0;
/// ... from this far on where home shows already (over a window: from
/// [`LIFT`], a quick short swipe is the dock's).
pub const FAST_MIN: f64 = 80.0;
/// Let go this fast downwards: on the way back.
pub const BACK_SPEED: f64 = 300.0;
/// A finger that has stood still this long (ms) has stopped.
pub const STOPPED_MS: u128 = 120;
/// Come back to under this share of the furthest it got: on the way back.
pub const BACK_SHARE: f64 = 0.5;
/// Let go this fast sideways (px/s): a flick.
pub const FLICK: f64 = 600.0;
/// ... and this many times more sideways than up or down.
const FLICK_SLANT: f64 = 1.2;
/// How small the carried window gets.
pub const MIN_SCALE: f64 = 0.5;
/// ... after this share of the panel's height.
const SCALE_SHARE: f64 = 0.6;

/// Between two windows sliding along the handle.
pub const SLIDE_GAP: f64 = 24.0;
/// Let go after this share of the panel's width: the next window stays.
pub const SLIDE_SHARE: f64 = 0.35;
/// ... or this fast (px/s).
pub const SLIDE_FLICK: f64 = 450.0;
/// With no window on that side the finger pulls this share of its way ...
const RUBBER: f64 = 0.25;
/// ... and at most this far.
const RUBBER_MAX: f64 = 60.0;

/// The bar on a panel `w` x `h`, in the panel's frame (whole px: it is
/// drawn crisp).
pub fn bar(w: f64, h: f64) -> Rect {
    let bw = BAR_W.min(w * 0.5).round();
    Rect::new(((w - bw) / 2.0).round(), h - BAR_BOTTOM - BAR_H, bw, BAR_H)
}

/// Whether a finger going down at `(x, y)` (global) on the panel `area` is
/// on the handle: the bar and [`GRIP_SIDE`] beside it, as deep as the edge
/// strip (`zone`).
pub fn on_bar(area: Area, x: f64, y: f64, zone: f64) -> bool {
    let b = bar(area.w, area.h);
    let (x, y) = (x - area.x, y - area.y);
    y < area.h && y >= area.h - zone && x >= b.x - GRIP_SIDE && x < b.x + b.w + GRIP_SIDE
}

/// How well a colour (straight RGB at an opacity) stands out from an opaque
/// background: the contrast ratio, 1 to 21.
pub fn contrast(color: ([f32; 4], f32), background: [f32; 3]) -> f64 {
    let luminance = |c: [f64; 3]| {
        let lin = |v: f64| if v <= 0.04045 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) };
        0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])
    };
    let bg = background.map(|v| v as f64);
    let a = color.1 as f64;
    let shown = [0, 1, 2].map(|i| color.0[i] as f64 * a + bg[i] * (1.0 - a));
    let (l, d) = (luminance(shown), luminance(bg));
    (l.max(d) + 0.05) / (l.min(d) + 0.05)
}

/// What decides whether a panel shows the handle.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Shows {
    /// Switched on (duo-wc.conf `gesture_handle`), and the edge swipes too.
    pub enabled: bool,
    /// The panel is lit and the pose uses it.
    pub lit: bool,
    /// The lock screen is up.
    pub locked: bool,
    /// The ambient (peek, glance) screen is up.
    pub ambient: bool,
    /// A full-screen window is in front (and the overview is not open).
    pub fullscreen: bool,
    /// An external display, laptop mode's panels, or a panel that is the
    /// display's touchpad.
    pub desk: bool,
}

impl Shows {
    /// Whether the handle is there.
    pub fn shown(&self) -> bool {
        self.enabled && self.lit && !self.locked && !self.ambient && !self.fullscreen && !self.desk
    }
}

/// How many positions a [`Track`] keeps.
const SAMPLES: usize = 8;
/// The speed is measured over the last this many ms.
const SPEED_MS: u32 = 80;

/// The last positions of a finger, for its speed when it lifts.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Track {
    at: [(f64, f64, u32); SAMPLES],
    len: usize,
}

impl Track {
    /// The finger is at `(x, y)` at `time` (ms).
    pub fn push(&mut self, x: f64, y: f64, time: u32) {
        if self.len == SAMPLES {
            self.at.copy_within(1.., 0);
            self.len -= 1;
        }
        self.at[self.len] = (x, y, time);
        self.len += 1;
    }

    /// Where the finger was last.
    pub fn last(&self) -> Option<(f64, f64)> {
        self.at[..self.len].last().map(|s| (s.0, s.1))
    }

    /// The speed (px/s) at `time`: from the oldest position of the last
    /// [`SPEED_MS`] to the newest one. A finger that stood still before it
    /// lifted has none.
    pub fn velocity(&self, time: u32) -> (f64, f64) {
        let recent = |s: &&(f64, f64, u32)| time.wrapping_sub(s.2) <= SPEED_MS;
        let samples = &self.at[..self.len];
        let (Some(first), Some(last)) = (samples.iter().find(recent), samples.last()) else {
            return (0.0, 0.0);
        };
        let dt = last.2.wrapping_sub(first.2);
        if dt == 0 || dt > SPEED_MS {
            return (0.0, 0.0);
        }
        // Up to the lift, so a stop shows as a lower speed.
        let dt = time.wrapping_sub(first.2).max(dt) as f64 / 1000.0;
        ((last.0 - first.0) / dt, (last.1 - first.1) / dt)
    }
}

/// The carried window's size against its own after `travel` up a panel
/// `panel_h` high.
pub fn carry_scale(travel: f64, panel_h: f64) -> f64 {
    let p = (travel / (panel_h * SCALE_SHARE).max(1.0)).clamp(0.0, 1.0);
    1.0 - (1.0 - MIN_SCALE) * (1.0 - (1.0 - p) * (1.0 - p))
}

/// The corners of a carried window's picture (logical px)...
pub const CARRY_RADIUS: f64 = 20.0;
/// ... which are all there once it has shrunk by this share.
const ROUND_BY: f64 = 0.12;

/// The corners' radius of a picture at `scale` of its window: none in its
/// place, so taking a window up and putting it back has no jump.
pub fn carry_radius(scale: f64) -> f64 {
    CARRY_RADIUS * ((1.0 - scale) / ROUND_BY).clamp(0.0, 1.0)
}

/// Where a window goes that changes panels with the carried one: the same
/// place on the panel `to` as it has on `from`.
pub fn across(rect: Rect, from: Rect, to: Rect) -> Rect {
    let (sx, sy) = (to.w / from.w.max(1.0), to.h / from.h.max(1.0));
    Rect::new(to.x + (rect.x - from.x) * sx, to.y + (rect.y - from.y) * sy, rect.w * sx, rect.h * sy)
}

/// Where the carried picture belongs: `base` (its place), shrunk to `scale`
/// around the finger, which went down at `start` and is at `at`. At the
/// start that is its place, also when the finger went down below it (on the
/// keyboard).
pub fn carried(base: Rect, start: (f64, f64), at: (f64, f64), scale: f64) -> Rect {
    // Under where it started there is nowhere to go.
    let y = at.1.min(start.1);
    Rect::new(
        at.0 - (start.0 - base.x) * scale,
        y - (start.1 - base.y) * scale,
        base.w * scale,
        base.h * scale,
    )
}

/// Where a window let go for home shrinks to while it fades: on from where
/// its picture is, a little further up and towards the panel's middle.
pub fn home_exit(picture: Rect, panel: Rect) -> Rect {
    let (w, h) = (picture.w * 0.45, picture.h * 0.45);
    let (cx, cy) = picture.center();
    let x = (cx + panel.center().0) / 2.0;
    Rect::new(x - w / 2.0, cy - panel.h * 0.06 - h / 2.0, w, h)
}

/// The panels as a swipe up sees them.
#[derive(Debug, Clone, Copy)]
pub struct Field<'a> {
    /// The panels a window can go to.
    pub panels: &'a [snap::Panel],
    /// The one the finger is on.
    pub index: usize,
    /// The carried window spans both.
    pub spans: bool,
    /// The finger has been outside the hinge band since it went down (one
    /// that starts beside the hinge is not at the hinge on purpose).
    pub left_band: bool,
}

impl Field<'_> {
    fn rects(&self) -> Vec<Rect> {
        self.panels.iter().map(|p| p.rect).collect()
    }

    /// The hinge, if the swipe can get there: not from the upper of two
    /// stacked panels, whose bottom edge it is.
    fn hinge(&self) -> Option<Hinge> {
        snap::hinge(&self.rects()).filter(|h| {
            h.other(self.index).is_some() && h.facing_side(self.index) != Some(crate::split::Side::Bottom)
        })
    }
}

/// What a finger at `at`, `travel` up from the bottom edge, points at: the
/// other panel at the hinge, both on the span pad, else nothing (its own
/// panel: what a lift does there is [`release`]'s).
pub fn throw_target(field: &Field, at: (f64, f64), travel: f64, cfg: &snap::Config) -> Option<Target> {
    field.hinge()?;
    if travel < THROW_MIN || !field.left_band {
        return None;
    }
    if !snap::in_hinge_band(&field.rects(), at.0, at.1, cfg) {
        return None;
    }
    snap::target(field.panels, at.0, at.1, snap::Context::default(), cfg)
}

/// The panel a flick at `(vx, vy)` sends the window to. Side by side:
/// towards the hinge; a window that spans both goes to the panel on that
/// side. Stacked: sideways either way (up is home, down is back).
pub fn flick_target(field: &Field, (vx, vy): (f64, f64)) -> Option<Target> {
    if vx.abs() < FLICK || vx.abs() < vy.abs() * FLICK_SLANT {
        return None;
    }
    let hinge = snap::hinge(&field.rects())?;
    let other = hinge.other(field.index)?;
    let to = match hinge {
        Hinge::Vertical { first, second, .. } => {
            let side = if vx < 0.0 { first } else { second };
            (field.spans || side == other).then_some(side)?
        }
        Hinge::Horizontal { .. } => other,
    };
    Some(Target::Panel(field.panels[to].name.clone()))
}

/// How much of the span pad shows for a finger this far from the hinge
/// strip (0 to 1): it comes up as the finger gets near, so a plain swipe
/// home never flashes it.
pub fn pad_strength(distance: f64, cfg: &snap::Config) -> f32 {
    let near = cfg.hinge_band + 30.0;
    let far = near + 90.0;
    let p = ((far - distance) / (far - near)).clamp(0.0, 1.0);
    (p * p * (3.0 - 2.0 * p)) as f32
}

/// How much of the small window's pad shows for a finger from the bottom edge
/// at `y` on a panel of height `h`: most swipes go home from lower down.
pub fn small_pad_strength(y: f64, h: f64) -> f32 {
    let p = ((0.62 - y / h.max(1.0)) / 0.2).clamp(0.0, 1.0);
    (p * p * (3.0 - 2.0 * p)) as f32
}

/// Whether a finger standing still opens the overview: not before it has
/// come some way, and not where it is aiming at the hinge or the pad.
pub fn may_hold(travel: f64, aiming: bool) -> bool {
    travel >= LIFT && !aiming
}

/// Whether a swipe up takes the window along yet: `travel` up, `sideways`
/// across. Before that it is the dock's.
pub fn takes_window(travel: f64, sideways: f64) -> bool {
    travel >= LIFT || sideways.abs() >= LIFT_SIDEWAYS
}

/// A swipe up as it lifts.
#[derive(Debug, Clone, PartialEq)]
pub struct Lift {
    /// How far up it is.
    pub travel: f64,
    /// The furthest it got.
    pub furthest: f64,
    /// Its speed (down is positive).
    pub velocity: (f64, f64),
    /// The panel's height.
    pub panel_h: f64,
    /// Where it points ([`throw_target`]); None too with nothing carried.
    pub target: Option<Target>,
    /// The panel shows home: no window to take, no dock to bring.
    pub home: bool,
    /// The finger has stopped ([`STOPPED_MS`]).
    pub stopped: bool,
    /// Where its speed sends the window ([`flick_target`]).
    pub flick: Option<Target>,
}

/// What a lifted swipe up does.
#[derive(Debug, Clone, PartialEq)]
pub enum Release {
    /// The window goes back into its place; nothing else.
    Back,
    /// Back into its place, and the shell's dock peeks.
    Short,
    /// Home (the app grid where home shows already).
    Long,
    /// The overview: the finger had stopped.
    Hold,
    /// To the other panel, or both.
    Throw(Target),
}

/// What letting go does.
pub fn release(lift: &Lift) -> Release {
    if lift.travel < SMALL {
        return Release::Back;
    }
    match (&lift.target, &lift.flick) {
        // Thrown past the span pad: to the other panel, not to both.
        (Some(Target::Span), Some(flick)) => return Release::Throw(flick.clone()),
        // A swipe home that ends up there: it was still going.
        (Some(Target::Small(_)), _) if lift.velocity.1 <= -FAST_UP => return Release::Long,
        (Some(target), _) => return Release::Throw(target.clone()),
        _ => {}
    }
    let (_, vy) = lift.velocity;
    if let Some(target) = &lift.flick {
        return Release::Throw(target.clone());
    }
    if vy >= BACK_SPEED || lift.travel < lift.furthest * BACK_SHARE {
        return Release::Back;
    }
    // Hardly a finger stands still for the whole of a hold: the sign over it
    // is the overview's by now (crate::fx::UpHint), so letting go is it.
    if lift.travel >= LIFT && lift.stopped {
        return Release::Hold;
    }
    let (long, fast) = if lift.home { (0.0, FAST_MIN) } else { (LIFT, LIFT) };
    if lift.travel >= (lift.panel_h * LONG_SWIPE_SHARE).max(long) || (vy <= -FAST_UP && lift.travel >= fast) {
        return Release::Long;
    }
    Release::Short
}

/// Which way a swipe along the handle goes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    /// The window used before this one (the finger went right).
    Previous,
    /// The one used after it (the finger went left).
    Next,
}

/// How far the windows slide for a finger that has moved `dx`: with it, or
/// a little and no further when there is no window to come.
pub fn slide_offset(dx: f64, has_previous: bool, has_next: bool) -> f64 {
    if (dx > 0.0 && has_previous) || (dx < 0.0 && has_next) {
        dx
    } else {
        (dx * RUBBER).clamp(-RUBBER_MAX, RUBBER_MAX)
    }
}

/// What letting go of the handle after `dx` at `vx` does on a panel `w`
/// wide (None: the window stays).
pub fn slide_release(dx: f64, vx: f64, w: f64, has_previous: bool, has_next: bool) -> Option<Step> {
    let step = if dx > 0.0 { Step::Previous } else { Step::Next };
    let there = match step {
        Step::Previous => has_previous,
        Step::Next => has_next && dx < 0.0,
    };
    let on = if vx.abs() >= SLIDE_FLICK { vx * dx > 0.0 } else { dx.abs() >= w * SLIDE_SHARE };
    (there && on).then_some(step)
}

/// The windows of a panel in the order they were used, kept while the
/// handle is swiped along again and again: going back twice reaches the
/// second last window, not the first again, and there is a way forward.
/// Using one (a touch on it) makes it the last used, and the order is taken
/// afresh.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Recents {
    output: String,
    order: Vec<u64>,
    at: usize,
}

impl Recents {
    /// A swipe along the handle of `output` starts: `stack` are its windows,
    /// the last used first, `front` the one it shows (None: home).
    pub fn start(&mut self, output: &str, stack: &[u64], front: Option<u64>) {
        let same = self.output == output
            && self.order.len() == stack.len()
            && stack.iter().all(|id| self.order.contains(id));
        if same && front.is_some() && self.order.get(self.at).copied() == front {
            return;
        }
        self.output = output.to_owned();
        self.order = front.into_iter().collect();
        self.order.extend(stack.iter().copied().filter(|id| Some(*id) != front));
        self.at = 0;
    }

    /// The window a step leads to, from `front` (None: home, where the last
    /// used one is the previous).
    pub fn to(&self, step: Step, front: Option<u64>) -> Option<u64> {
        let at = match (step, front) {
            (Step::Previous, None) => 0,
            (Step::Previous, Some(_)) => self.at + 1,
            (Step::Next, None) => return None,
            (Step::Next, Some(_)) => self.at.checked_sub(1)?,
        };
        self.order.get(at).copied()
    }

    /// The step was made: `id` shows now.
    pub fn went(&mut self, id: u64) {
        self.at = self.order.iter().position(|o| *o == id).unwrap_or(0);
    }

    /// A window was used: the order is taken afresh next time.
    pub fn forget(&mut self) {
        self.order.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn panel(name: &str, rect: Rect) -> snap::Panel {
        snap::Panel { name: name.into(), rect, zone: rect, can_split: true }
    }

    /// Two panels side by side (portrait).
    fn beside() -> Vec<snap::Panel> {
        vec![
            panel("DSI-1", Rect::new(0.0, 0.0, 538.0, 757.0)),
            panel("DSI-2", Rect::new(564.0, 0.0, 538.0, 757.0)),
        ]
    }

    /// Two panels one above the other (landscape).
    fn stacked() -> Vec<snap::Panel> {
        vec![
            panel("DSI-1", Rect::new(0.0, 0.0, 757.0, 538.0)),
            panel("DSI-2", Rect::new(0.0, 564.0, 757.0, 538.0)),
        ]
    }

    fn field(panels: &[snap::Panel], index: usize) -> Field<'_> {
        Field { panels, index, spans: false, left_band: true }
    }

    fn to(name: &str) -> Option<Target> {
        Some(Target::Panel(name.into()))
    }

    fn lift(travel: f64, vy: f64) -> Lift {
        Lift {
            travel,
            furthest: travel,
            velocity: (0.0, vy),
            panel_h: 757.0,
            target: None,
            home: false,
            stopped: false,
            flick: None,
        }
    }

    #[test]
    fn the_bar_is_at_the_bottom_middle_both_ways_up() {
        for (w, h) in [(538.0, 757.0), (757.0, 538.0)] {
            let b = bar(w, h);
            assert!((b.center().0 - w / 2.0).abs() <= 0.5);
            assert!(b.y + b.h < h && b.y > h - crate::gesture::EDGE_ZONE);
            assert_eq!((b.x.fract(), b.y.fract(), b.w.fract()), (0.0, 0.0, 0.0));
        }
    }

    #[test]
    fn a_finger_is_on_the_handle_only_around_the_bar() {
        let area = Area { x: 564.0, y: 0.0, w: 538.0, h: 757.0 };
        let middle = 564.0 + 269.0;
        assert!(on_bar(area, middle, 750.0, 20.0));
        assert!(on_bar(area, middle - 60.0 - GRIP_SIDE + 1.0, 740.0, 20.0));
        assert!(!on_bar(area, middle - 60.0 - GRIP_SIDE - 1.0, 750.0, 20.0));
        assert!(!on_bar(area, middle + 60.0 + GRIP_SIDE + 1.0, 750.0, 20.0));
        assert!(!on_bar(area, middle, 757.0 - 21.0, 20.0), "above the strip");
        assert!(!on_bar(area, middle, 757.0, 20.0));
        assert!(!on_bar(area, 269.0, 750.0, 20.0), "the other panel");
    }

    #[test]
    fn the_bar_reads_on_light_dark_and_in_between() {
        for v in 0..=20 {
            let v = v as f32 / 20.0;
            let best = contrast(BAR_FILL, [v; 3]).max(contrast(BAR_EDGE, [v; 3]));
            assert!(best >= 3.0, "only {best:.1} on {v}");
        }
    }

    #[test]
    fn the_handle_is_only_where_it_does_something() {
        let on = Shows { enabled: true, lit: true, ..Shows::default() };
        assert!(on.shown());
        assert!(!Shows::default().shown());
        assert!(!Shows { enabled: false, ..on }.shown());
        assert!(!Shows { lit: false, ..on }.shown());
        assert!(!Shows { locked: true, ..on }.shown());
        assert!(!Shows { ambient: true, ..on }.shown());
        assert!(!Shows { fullscreen: true, ..on }.shown());
        assert!(!Shows { desk: true, ..on }.shown());
    }

    #[test]
    fn the_speed_is_the_last_moments() {
        let mut t = Track::default();
        assert_eq!(t.velocity(0), (0.0, 0.0));
        // Slow for long, then 1200 px/s up over more samples than are kept.
        for i in 0..20u32 {
            t.push(300.0, 700.0 - i as f64, i * 11);
        }
        for i in 1..=12u32 {
            t.push(300.0, 681.0 - i as f64 * 13.2, 209 + i * 11);
        }
        let end = 209 + 12 * 11;
        let (vx, vy) = t.velocity(end);
        assert!(vx.abs() < 1e-9 && (vy + 1200.0).abs() < 60.0, "{vy}");
        // It stands still 100 ms and lifts: no speed.
        assert_eq!(t.velocity(end + 100), (0.0, 0.0));
        // The clock wraps.
        let mut t = Track::default();
        t.push(0.0, 0.0, u32::MAX - 10);
        t.push(20.0, 0.0, 9);
        assert!((t.velocity(9).0 - 1000.0).abs() < 1.0);
    }

    #[test]
    fn the_window_starts_in_its_place_and_shrinks_under_the_finger() {
        let base = Rect::new(0.0, 28.0, 538.0, 729.0);
        let start = (300.0, 750.0);
        let r = carried(base, start, start, carry_scale(0.0, 757.0));
        assert!((r.x - base.x).abs() < 1e-9 && (r.y - base.y).abs() < 1e-9 && r.w == base.w);
        // The finger keeps the point of the window it holds.
        let at = (340.0, 550.0);
        let k = carry_scale(200.0, 757.0);
        let r = carried(base, start, at, k);
        assert!(k < 1.0 && k > MIN_SCALE);
        assert!(((at.0 - r.x) / r.w - (300.0 / 538.0)).abs() < 1e-9);
        assert!((r.y + r.h - at.1).abs() < 8.0);
        // Never smaller than this, and never down out of the panel.
        assert_eq!(carry_scale(5000.0, 757.0), MIN_SCALE);
        assert_eq!(carried(base, start, (300.0, 770.0), 1.0).y, base.y);
        // Shrinks all the way without a step.
        let mut last = 1.0;
        for travel in 0..757 {
            let k = carry_scale(travel as f64, 757.0);
            assert!(k <= last && last - k < 0.003);
            last = k;
        }
    }

    #[test]
    fn a_window_over_a_keyboard_does_not_jump_down_to_the_finger() {
        // Its room ends above the keyboard, the finger starts below it.
        let base = Rect::new(0.0, 28.0, 538.0, 470.0);
        let r = carried(base, (300.0, 750.0), (300.0, 722.0), carry_scale(28.0, 757.0));
        assert!(r.y + r.h < base.y + base.h);
        assert!(r.y > base.y - 28.0);
    }

    #[test]
    fn letting_go_long_or_fast_is_home_short_is_the_dock() {
        assert_eq!(release(&lift(300.0, 0.0)), Release::Long);
        assert_eq!(release(&lift(757.0 * LONG_SWIPE_SHARE, -100.0)), Release::Long);
        assert_eq!(release(&lift(120.0, -200.0)), Release::Short);
        assert_eq!(release(&lift(LIFT, -FAST_UP)), Release::Long);
        // Fast but hardly moved: the dock.
        assert_eq!(release(&lift(LIFT - 1.0, -2000.0)), Release::Short);
        assert_eq!(release(&lift(30.0, -2000.0)), Release::Short);
        // A finger that stopped means the overview, over an app as on the
        // home screen; one still going home, or there the app grid.
        assert_eq!(release(&Lift { stopped: true, ..lift(200.0, 0.0) }), Release::Hold);
        assert_eq!(release(&Lift { stopped: true, ..lift(LIFT - 1.0, 0.0) }), Release::Short);
        assert_eq!(release(&Lift { home: true, stopped: true, ..lift(200.0, 0.0) }), Release::Hold);
        assert_eq!(release(&Lift { home: true, ..lift(200.0, -400.0) }), Release::Long);
        assert_eq!(release(&lift(200.0, -10.0)), Release::Long);
        // There is no dock to bring there: the app grid.
        assert_eq!(release(&Lift { home: true, ..lift(FAST_MIN, -2000.0) }), Release::Long);
        assert_eq!(release(&lift(SMALL - 1.0, -2000.0)), Release::Back);
    }

    #[test]
    fn a_finger_that_comes_back_puts_the_window_back() {
        assert_eq!(release(&Lift { furthest: 400.0, ..lift(190.0, 0.0) }), Release::Back);
        assert_eq!(release(&Lift { furthest: 400.0, ..lift(30.0, 0.0) }), Release::Back);
        assert_eq!(release(&lift(300.0, BACK_SPEED)), Release::Back);
        // A little less than the furthest is a finger letting go.
        assert_eq!(release(&Lift { furthest: 320.0, ..lift(300.0, 50.0) }), Release::Long);
    }

    #[test]
    fn side_by_side_the_hinge_is_the_other_panel_and_the_pad_both() {
        let p = beside();
        let cfg = snap::Config::default();
        let left = field(&p, 0);
        assert_eq!(throw_target(&left, (520.0, 300.0), 450.0, &cfg), to("DSI-2"));
        assert_eq!(throw_target(&left, (520.0, 60.0), 690.0, &cfg), Some(Target::Span));
        // Where a throw goes over there is no pad.
        assert_eq!(throw_target(&left, (520.0, 520.0), 230.0, &cfg), to("DSI-2"));
        assert_eq!(throw_target(&left, (300.0, 300.0), 450.0, &cfg), None);
        // No halves from here, whatever else is on the panel.
        assert_eq!(throw_target(&left, (10.0, 300.0), 450.0, &cfg), None);
        assert_eq!(throw_target(&field(&p, 1), (580.0, 300.0), 450.0, &cfg), to("DSI-1"));
        // Hardly up yet, or it only started beside the hinge.
        assert_eq!(throw_target(&left, (520.0, 720.0), 30.0, &cfg), None);
        let beside_it = Field { left_band: false, ..left };
        assert_eq!(throw_target(&beside_it, (520.0, 520.0), 230.0, &cfg), None);
        // It wins over the distance.
        let l = Lift { target: to("DSI-2"), ..lift(400.0, -2000.0) };
        assert_eq!(release(&l), Release::Throw(Target::Panel("DSI-2".into())));
        // On the pad: both, unless it is thrown past it.
        let small = Lift { target: Some(Target::Small("DSI-1".into())), ..lift(690.0, 0.0) };
        assert_eq!(release(&small), Release::Throw(Target::Small("DSI-1".into())));
        assert_eq!(release(&Lift { velocity: (0.0, -2000.0), ..small }), Release::Long);
        let l = Lift { target: Some(Target::Span), ..lift(690.0, 0.0) };
        assert_eq!(release(&l), Release::Throw(Target::Span));
        let l = Lift { flick: to("DSI-2"), ..l };
        assert_eq!(release(&l), Release::Throw(Target::Panel("DSI-2".into())));
    }

    #[test]
    fn stacked_only_the_lower_panel_reaches_the_hinge() {
        let p = stacked();
        let cfg = snap::Config::default();
        let lower = field(&p, 1);
        assert_eq!(throw_target(&lower, (200.0, 580.0), 500.0, &cfg), to("DSI-1"));
        assert_eq!(throw_target(&lower, (60.0, 580.0), 500.0, &cfg), Some(Target::Span));
        assert_eq!(throw_target(&lower, (200.0, 800.0), 280.0, &cfg), None);
        // The upper panel's bottom edge is the hinge: coming back there is
        // coming back.
        let upper = field(&p, 0);
        for x in [200.0, 520.0] {
            assert_eq!(throw_target(&upper, (x, 520.0), 60.0, &cfg), None);
        }
        // A sideways flick goes over from either.
        assert_eq!(flick_target(&upper, (900.0, 0.0)), to("DSI-2"));
        assert_eq!(flick_target(&lower, (-900.0, 0.0)), to("DSI-1"));
    }

    #[test]
    fn one_panel_has_no_other() {
        let p = vec![panel("DSI-1", Rect::new(0.0, 0.0, 538.0, 757.0))];
        let f = field(&p, 0);
        assert_eq!(throw_target(&f, (530.0, 300.0), 450.0, &snap::Config::default()), None);
        assert_eq!(flick_target(&f, (2000.0, 0.0)), None);
    }

    #[test]
    fn a_flick_goes_towards_the_hinge() {
        let p = beside();
        assert_eq!(flick_target(&field(&p, 0), (FLICK, -100.0)), to("DSI-2"));
        assert_eq!(flick_target(&field(&p, 0), (-900.0, 0.0)), None, "away from the hinge");
        assert_eq!(flick_target(&field(&p, 1), (-900.0, 0.0)), to("DSI-1"));
        assert_eq!(flick_target(&field(&p, 0), (FLICK - 1.0, 0.0)), None);
        assert_eq!(flick_target(&field(&p, 0), (900.0, -900.0)), None, "as much up as across");
        // A spanning window goes to the side of the flick, from either panel.
        let both = Field { spans: true, ..field(&p, 0) };
        assert_eq!(flick_target(&both, (-900.0, 0.0)), to("DSI-1"));
        assert_eq!(flick_target(&both, (900.0, 0.0)), to("DSI-2"));
        // Not before it is a swipe at all; then before the distance counts.
        let l = |travel| Lift { flick: to("DSI-2"), ..lift(travel, -100.0) };
        assert_eq!(release(&l(20.0)), Release::Back);
        assert_eq!(release(&l(300.0)), Release::Throw(Target::Panel("DSI-2".into())));
    }

    #[test]
    fn the_pad_comes_up_near_the_hinge_without_a_step() {
        let cfg = snap::Config::default();
        assert_eq!(pad_strength(269.0, &cfg), 0.0);
        assert_eq!(pad_strength(cfg.hinge_band, &cfg), 1.0);
        let mut last = 0.0;
        for d in (0..300).rev() {
            let s = pad_strength(d as f64, &cfg);
            assert!(s >= last && s - last < 0.03);
            last = s;
        }
    }

    #[test]
    fn aiming_at_the_hinge_does_not_open_the_overview() {
        assert!(may_hold(LIFT, false));
        assert!(!may_hold(LIFT, true));
        assert!(!may_hold(SMALL - 1.0, false));
    }

    #[test]
    fn home_goes_on_from_the_picture() {
        let panel = Rect::new(564.0, 0.0, 538.0, 757.0);
        let picture = Rect::new(600.0, 200.0, 300.0, 400.0);
        let r = home_exit(picture, panel);
        assert!(r.w < picture.w && r.center().1 < picture.center().1);
        assert!(r.center().0 > picture.center().0 && r.center().0 < panel.center().0);
    }

    #[test]
    fn sliding_needs_a_window_to_come() {
        assert_eq!(slide_offset(200.0, true, false), 200.0);
        assert_eq!(slide_offset(-200.0, true, false), -50.0);
        assert_eq!(slide_offset(-900.0, true, false), -RUBBER_MAX);
        assert_eq!(slide_offset(-200.0, false, true), -200.0);
    }

    #[test]
    fn sliding_far_or_fast_switches() {
        let w = 538.0;
        assert_eq!(slide_release(w * SLIDE_SHARE, 0.0, w, true, true), Some(Step::Previous));
        assert_eq!(slide_release(-w * SLIDE_SHARE, 0.0, w, true, true), Some(Step::Next));
        assert_eq!(slide_release(100.0, 0.0, w, true, true), None);
        assert_eq!(slide_release(60.0, SLIDE_FLICK, w, true, true), Some(Step::Previous));
        // Flicked back: it stays, however far it was.
        assert_eq!(slide_release(300.0, -SLIDE_FLICK, w, true, true), None);
        // Nothing there.
        assert_eq!(slide_release(300.0, 900.0, w, false, true), None);
        assert_eq!(slide_release(-300.0, -900.0, w, true, false), None);
        assert_eq!(slide_release(0.0, 0.0, w, true, true), None);
    }

    #[test]
    fn going_back_twice_reaches_the_second_last_window() {
        let mut r = Recents::default();
        r.start("DSI-1", &[1, 2, 3], Some(1));
        assert_eq!(r.to(Step::Next, Some(1)), None);
        assert_eq!(r.to(Step::Previous, Some(1)), Some(2));
        r.went(2);
        // The stack has 2 in front now; the order stays.
        r.start("DSI-1", &[2, 1, 3], Some(2));
        assert_eq!(r.to(Step::Previous, Some(2)), Some(3));
        assert_eq!(r.to(Step::Next, Some(2)), Some(1));
        r.went(3);
        r.start("DSI-1", &[3, 2, 1], Some(3));
        assert_eq!(r.to(Step::Previous, Some(3)), None);
        // 3 is used: it is the last used now.
        r.forget();
        r.start("DSI-1", &[3, 2, 1], Some(3));
        assert_eq!(r.to(Step::Previous, Some(3)), Some(2));
        assert_eq!(r.to(Step::Next, Some(3)), None);
    }

    #[test]
    fn the_order_is_taken_afresh_when_the_windows_change() {
        let mut r = Recents::default();
        r.start("DSI-1", &[1, 2, 3], Some(1));
        r.went(2);
        // A new window, another panel, another window in front.
        r.start("DSI-1", &[4, 2, 1, 3], Some(4));
        assert_eq!(r.to(Step::Previous, Some(4)), Some(2));
        r.went(2);
        r.start("DSI-2", &[2, 4, 1, 3], Some(2));
        assert_eq!(r.to(Step::Previous, Some(2)), Some(4));
        r.start("DSI-2", &[3, 2, 4, 1], Some(3));
        assert_eq!(r.to(Step::Next, Some(3)), None);
    }

    #[test]
    fn from_home_the_last_used_window_comes_back() {
        let mut r = Recents::default();
        r.start("DSI-1", &[5, 6], None);
        assert_eq!(r.to(Step::Previous, None), Some(5));
        assert_eq!(r.to(Step::Next, None), None);
        // One set aside alone behind the front one is the one before it.
        r.start("DSI-1", &[5, 6], Some(6));
        assert_eq!(r.to(Step::Previous, Some(6)), Some(5));
        // An empty panel has nothing.
        r.start("DSI-1", &[], None);
        assert_eq!(r.to(Step::Previous, None), None);
    }

    #[test]
    fn the_corners_round_as_the_window_leaves_its_place() {
        assert_eq!(carry_radius(1.0), 0.0);
        assert_eq!(carry_radius(1.1), 0.0);
        assert!(carry_radius(0.95) > 0.0 && carry_radius(0.95) < CARRY_RADIUS);
        assert_eq!(carry_radius(0.8), CARRY_RADIUS);
        assert_eq!(carry_radius(crate::handle::carry_scale(500.0, 757.0)), CARRY_RADIUS);
    }

    #[test]
    fn a_window_making_room_keeps_its_place_on_the_other_panel() {
        let (a, b) = (Rect::new(0.0, 0.0, 538.0, 757.0), Rect::new(572.0, 0.0, 538.0, 757.0));
        let full = Rect::new(572.0, 48.0, 538.0, 709.0);
        assert_eq!(across(full, b, a), Rect::new(0.0, 48.0, 538.0, 709.0));
        assert_eq!(across(across(full, b, a), a, b), full);
        // A dialog stays in the middle; stacked panels.
        let low = Rect::new(0.0, 572.0, 757.0, 538.0);
        let high = Rect::new(0.0, 0.0, 757.0, 538.0);
        assert_eq!(
            across(Rect::new(178.0, 700.0, 400.0, 200.0), low, high),
            Rect::new(178.0, 128.0, 400.0, 200.0)
        );
    }

    #[test]
    fn a_swipe_is_the_docks_first() {
        assert!(!takes_window(60.0, 5.0));
        assert!(!takes_window(LIFT - 1.0, 30.0));
        assert!(takes_window(LIFT, 0.0));
        assert!(takes_window(60.0, LIFT_SIDEWAYS), "one to the side means the window");
        const { assert!(SMALL < LIFT) };
        assert!(!may_hold(LIFT - 1.0, false));
    }
}
