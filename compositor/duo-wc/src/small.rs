//! Small windows on the phone's panels: an app in a frame of its own over
//! the others.
//!
//! Any app can be one (its menu, the overview): a bar on top to move it by
//! with its buttons, the app below, a grip on its lower right corner. It
//! lies over the panel's other windows and over the home screen, and it may
//! lie across the hinge. Pushed over an outer edge it is tucked away, a tab
//! on that edge brings it back.
//!
//! Most apps are drawn for a phone's width and more: an app is asked for at
//! least [`COMFORT_W`] and its picture scaled down into the frame
//! ([`client`]). One that will not be that narrow says so by drawing wider,
//! and is scaled down further.
//!
//! A frame is kept relative to its panel's corner (a turned phone, a panel
//! used alone: it goes along). Pure: no Smithay types. The live part is
//! [`crate::smallwin`].

use crate::overview::Rect;

/// The bar's height.
pub const BAR: f64 = 34.0;
/// The bar's round buttons.
pub const BUTTON: f64 = 24.0;
/// The frame's corners.
pub const RADIUS: f64 = 16.0;
/// The least a frame gets.
pub const MIN: (f64, f64) = (220.0, 200.0);
/// An app is asked to be this wide or wider and scaled down.
pub const COMFORT_W: f64 = 400.0;
/// ... but never smaller than this for that.
const LEAST_SCALE: f64 = 0.6;
/// The tab of one tucked away.
pub const TAB: (f64, f64) = (22.0, 84.0);
/// How far around it a finger still means the tab.
const TAB_SLOP: f64 = 12.0;
/// The grip: how far into the frame and out of it.
const GRIP_IN: f64 = 14.0;
const GRIP_OUT: f64 = 24.0;
/// How many are open at once; one more sends the oldest home.
pub const MOST: usize = 4;
/// Let go with this share of it over an outer edge: tucked away.
const TUCK_SHARE: f64 = 0.3;
/// Let go this fast sideways (px/s): thrown.
const THROW: f64 = 900.0;
/// From the frame to the edges of its room when it opens.
const MARGIN: f64 = 16.0;

/// A side edge.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    /// The left one.
    Left,
    /// The right one.
    Right,
}

/// A window's frame.
#[derive(Debug, Clone, PartialEq)]
pub struct Frame {
    /// The whole of it, its bar included, from its panel's corner.
    pub rect: Rect,
    /// The least the app has been seen to be wide.
    pub least: (f64, f64),
    /// Tucked away at this edge.
    pub tucked: Option<Side>,
}

/// What of a frame a finger is on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Part {
    /// The bar: moves it.
    Bar,
    /// Its close button.
    Close,
    /// The button that makes it fill its panel.
    Full,
    /// The corner that resizes it.
    Grip,
    /// The app.
    App,
}

/// Where a window opens in `room` (its panel less the bars), the `nth` one.
pub fn opening(room: Rect, nth: usize) -> Rect {
    let w = (room.w * 0.6).max(MIN.0).min(room.w - 2.0 * MARGIN).max(1.0);
    let h = (room.h * 0.62).max(MIN.1).min(room.h - 2.0 * MARGIN).max(1.0);
    let step = 30.0 * (nth % MOST) as f64;
    let rect = Rect::new(room.x + room.w - w - MARGIN - step, room.y + MARGIN + step, w, h);
    kept(rect, room)
}

/// A frame moved (and, bigger than the room, cut) to lie inside `room`.
pub fn kept(r: Rect, room: Rect) -> Rect {
    let (w, h) = (r.w.min(room.w), r.h.min(room.h));
    Rect::new(r.x.min(room.x + room.w - w).max(room.x), r.y.min(room.y + room.h - h).max(room.y), w, h)
}

/// Under a finger it may hang over the sides, its bar always reachable.
pub fn dragged(start: Rect, dx: f64, dy: f64, room: Rect) -> Rect {
    let x = (start.x + dx).clamp(room.x - start.w * 0.7, room.x + room.w - start.w * 0.3);
    let y = (start.y + dy).min(room.y + room.h - BAR).max(room.y);
    Rect::new(x, y, start.w, start.h)
}

/// The frame with its lower right corner moved.
pub fn resized(start: Rect, dx: f64, dy: f64, room: Rect) -> Rect {
    let w = (start.w + dx).min(room.x + room.w - start.x).max(MIN.0);
    let h = (start.h + dy).min(room.y + room.h - start.y).max(MIN.1);
    Rect::new(start.x, start.y, w, h)
}

/// The app's part of a frame.
pub fn content(r: Rect) -> Rect {
    Rect::new(r.x, r.y + BAR, r.w, (r.h - BAR).max(1.0))
}

/// The frame around an app's picture.
pub fn around(c: Rect) -> Rect {
    Rect::new(c.x, c.y - BAR, c.w, c.h + BAR)
}

/// What the app is asked to be for the picture `content`, and the scale its
/// picture is drawn at. `least`: what it will not be smaller than;
/// `scales`: it can be drawn smaller than it is.
pub fn client(content: Rect, least: (f64, f64), scales: bool) -> ((i32, i32), f64) {
    if !scales {
        return ((content.w.round() as i32, content.h.round() as i32), 1.0);
    }
    let comfort = COMFORT_W.min(content.w / LEAST_SCALE).max(content.w);
    let wide = content.w / comfort.max(least.0).round();
    // Too tall as well: all of it is seen, smaller.
    let factor = if least.1 > 0.0 { wide.min(content.h / least.1) } else { wide };
    (((content.w / factor).round() as i32, (content.h / factor).round() as i32), factor)
}

/// The close button and the one beside it, on the bar's right.
pub fn buttons(r: Rect) -> (Rect, Rect) {
    let y = r.y + (BAR - BUTTON) / 2.0;
    let close = Rect::new(r.x + r.w - BUTTON - 6.0, y, BUTTON, BUTTON);
    (close, close.offset(-(BUTTON + 10.0), 0.0))
}

/// The grip's mark on the lower right corner.
pub fn grip(r: Rect) -> Rect {
    Rect::new(r.x + r.w - 10.0, r.y + r.h - 10.0, 20.0, 20.0)
}

/// What of the frame `r` is at a point.
pub fn part_at(r: Rect, x: f64, y: f64) -> Option<Part> {
    let (dx, dy) = (x - (r.x + r.w), y - (r.y + r.h));
    let near = |d: f64| (-GRIP_IN..=GRIP_OUT).contains(&d);
    if near(dx) && near(dy) {
        return Some(Part::Grip);
    }
    if !r.contains(x, y) {
        return None;
    }
    if y >= r.y + BAR {
        return Some(Part::App);
    }
    let (close, full) = buttons(r);
    if x >= close.x - 5.0 {
        Some(Part::Close)
    } else if x >= full.x - 5.0 {
        Some(Part::Full)
    } else {
        Some(Part::Bar)
    }
}

/// The tab of a frame tucked away, at the edge of the whole `room`.
pub fn tab(r: Rect, side: Side, room: Rect) -> Rect {
    let y = (r.y + r.h / 2.0 - TAB.1 / 2.0).min(room.y + room.h - TAB.1).max(room.y);
    let x = match side {
        Side::Left => room.x,
        Side::Right => room.x + room.w - TAB.0,
    };
    Rect::new(x, y, TAB.0, TAB.1)
}

/// Whether a finger there means that tab.
pub fn on_tab(tab: Rect, x: f64, y: f64) -> bool {
    Rect::new(tab.x - TAB_SLOP, tab.y - TAB_SLOP, tab.w + 2.0 * TAB_SLOP, tab.h + 2.0 * TAB_SLOP)
        .contains(x, y)
}

/// Where a frame let go ends up.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Rest {
    /// There.
    At(Rect),
    /// Tucked away.
    Tuck(Side),
}

/// A frame let go at `r`, moving at `vx`, taken from `start`, in `room`
/// (both panels when both are in use); `panels`: the rooms of those side by
/// side. A throw goes to the panel beside the one it was taken from, however
/// far the finger had carried it, and from the last one over its edge.
pub fn let_go(start: Rect, r: Rect, vx: f64, room: Rect, panels: &[Rect]) -> Rest {
    if vx.abs() >= THROW {
        let right = vx > 0.0;
        let next = if right {
            panels.iter().filter(|p| p.x > start.x).min_by(|a, b| a.x.total_cmp(&b.x))
        } else {
            let end = start.x + start.w;
            panels.iter().filter(|p| p.x + p.w < end).max_by(|a, b| a.x.total_cmp(&b.x))
        };
        let Some(next) = next else {
            return Rest::Tuck(if right { Side::Right } else { Side::Left });
        };
        // The same place there, if it was on one panel.
        let here = panels.iter().find(|p| start.x >= p.x && start.x + start.w <= p.x + p.w);
        let x = here.map(|p| next.x + start.x - p.x).unwrap_or(r.x);
        return Rest::At(kept(Rect::new(x, r.y, r.w, r.h), *next));
    }
    if room.x - r.x >= r.w * TUCK_SHARE {
        return Rest::Tuck(Side::Left);
    }
    if r.x + r.w - (room.x + room.w) >= r.w * TUCK_SHARE {
        return Rest::Tuck(Side::Right);
    }
    Rest::At(kept(r, room))
}

#[cfg(test)]
mod tests {
    use super::*;

    const LEFT: Rect = Rect { x: 0.0, y: 30.0, w: 538.0, h: 727.0 };
    const RIGHT: Rect = Rect { x: 604.0, y: 30.0, w: 538.0, h: 727.0 };
    const BOTH: Rect = Rect { x: 0.0, y: 30.0, w: 1142.0, h: 727.0 };

    fn inside(r: Rect, room: Rect) -> bool {
        r.x >= room.x && r.y >= room.y && r.x + r.w <= room.x + room.w && r.y + r.h <= room.y + room.h
    }

    #[test]
    fn they_open_inside_the_room_and_not_on_each_other() {
        let all: Vec<Rect> = (0..MOST).map(|n| opening(RIGHT, n)).collect();
        for (i, r) in all.iter().enumerate() {
            assert!(inside(*r, RIGHT), "{i}: {r:?}");
            assert!(r.w >= MIN.0 && r.h >= MIN.1);
            // Its bar's middle is not under the next one's.
            assert!(i == 0 || (all[i - 1].x - r.x).abs() >= 30.0);
        }
        // A turned panel, the keyboard up: still inside.
        let low = Rect::new(0.0, 30.0, 757.0, 220.0);
        assert!(inside(opening(low, 2), low));
    }

    #[test]
    fn an_app_is_asked_for_a_phones_width() {
        let c = content(opening(LEFT, 0));
        let ((w, h), f) = client(c, (0.0, 0.0), true);
        assert_eq!(w, 400);
        assert!((w as f64 * f - c.w).abs() < 0.01 && (h as f64 * f - c.h).abs() < 1.0);
        // Never tiny for it.
        let ((w, _), f) = client(Rect::new(0.0, 0.0, 220.0, 200.0), (0.0, 0.0), true);
        assert!(f >= LEAST_SCALE - 1e-3 && w < 400);
        // One that will not be narrower than 700 is scaled down further.
        let ((w, _), f) = client(c, (700.0, 0.0), true);
        assert_eq!(w, 700);
        assert!((f - c.w / 700.0).abs() < 1e-9);
        // Nor one that will not be lower than 616.
        let ((w, h), f) = client(c, (0.0, 616.0), true);
        assert_eq!(h, 616);
        assert!(w > 400 && (w as f64 * f - c.w).abs() < 1.0);
        // A wide frame is not scaled up.
        assert_eq!(client(Rect::new(0.0, 0.0, 900.0, 500.0), (0.0, 0.0), true), ((900, 500), 1.0));
        assert_eq!(client(c, (700.0, 0.0), false).1, 1.0);
    }

    #[test]
    fn the_parts_of_a_frame() {
        let r = Rect::new(100.0, 100.0, 300.0, 400.0);
        let (close, full) = buttons(r);
        let mid = |b: Rect| (b.x + b.w / 2.0, b.y + b.h / 2.0);
        assert_eq!(part_at(r, mid(close).0, mid(close).1), Some(Part::Close));
        assert_eq!(part_at(r, mid(full).0, mid(full).1), Some(Part::Full));
        assert_eq!(part_at(r, 200.0, 110.0), Some(Part::Bar));
        assert_eq!(part_at(r, 200.0, 300.0), Some(Part::App));
        assert_eq!(part_at(r, 405.0, 505.0), Some(Part::Grip));
        assert_eq!(part_at(r, 380.0, 480.0), Some(Part::App), "the app keeps its corner");
        assert_eq!(part_at(r, 90.0, 300.0), None);
        assert_eq!(around(content(r)), r);
    }

    #[test]
    fn let_go_it_stays_goes_over_or_is_tucked_away() {
        let r = Rect::new(150.0, 100.0, 300.0, 400.0);
        let panels = [LEFT, RIGHT];
        let go = |start: Rect, by: f64, vx: f64| let_go(start, start.offset(by, 0.0), vx, BOTH, &panels);
        assert_eq!(go(r, 20.0, 100.0), Rest::At(r.offset(20.0, 0.0)));
        // Across the hinge it stays.
        let over = Rect::new(400.0, 100.0, 300.0, 400.0);
        assert_eq!(go(over, 0.0, 0.0), Rest::At(over));
        // Thrown to the other panel: the same place there, however far the
        // finger had it.
        for by in [30.0, 350.0, 600.0] {
            assert_eq!(go(r, by, 1500.0), Rest::At(Rect::new(754.0, 100.0, 300.0, 400.0)), "{by}");
        }
        let there = Rect::new(754.0, 100.0, 300.0, 400.0);
        assert_eq!(go(there, -400.0, -1500.0), Rest::At(r));
        // From over the hinge: all of it onto that panel.
        assert_eq!(go(over, 20.0, 1500.0), Rest::At(Rect::new(604.0, 100.0, 300.0, 400.0)));
        assert_eq!(go(over, -20.0, -1500.0), Rest::At(Rect::new(238.0, 100.0, 300.0, 400.0)));
        // Thrown at an outer edge, or pushed over it.
        assert_eq!(go(r, -50.0, -1500.0), Rest::Tuck(Side::Left));
        assert_eq!(go(there, 50.0, 1500.0), Rest::Tuck(Side::Right));
        assert_eq!(go(r, -250.0, 0.0), Rest::Tuck(Side::Left));
        assert_eq!(go(r, 810.0, 0.0), Rest::Tuck(Side::Right));
        // A little over it comes back.
        let Rest::At(back) = go(r, -190.0, 0.0) else { panic!() };
        assert_eq!(back.x, 0.0);
    }

    #[test]
    fn it_can_always_be_taken_back() {
        let r = Rect::new(150.0, 100.0, 300.0, 400.0);
        for (dx, dy) in [(-5000.0, -5000.0), (5000.0, 5000.0)] {
            let d = dragged(r, dx, dy, BOTH);
            assert!(d.y >= BOTH.y && d.y + BAR <= BOTH.y + BOTH.h);
            assert!(d.x + d.w > BOTH.x + 60.0 && d.x < BOTH.x + BOTH.w - 60.0);
        }
        let s = resized(r, -5000.0, -5000.0, BOTH);
        assert_eq!((s.w, s.h), MIN);
        assert!(inside(resized(r, 5000.0, 5000.0, BOTH), BOTH));
        for side in [Side::Left, Side::Right] {
            let t = tab(r, side, BOTH);
            assert!(inside(t, BOTH));
            assert!(on_tab(t, t.x + 5.0, t.y + 5.0) && !on_tab(t, t.x + 5.0, t.y - 40.0));
        }
    }
}
