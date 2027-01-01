//! Spring animations: everything the compositor moves (a window carried by
//! its top, a window flying to where it was dropped, a window opening or
//! going home, the back arrow) moves on a damped spring, not on a fixed
//! curve: a spring can be given a new target halfway (the finger moved on)
//! and keeps its speed, so nothing jumps.
//!
//! Evaluated in closed form from the moment the spring was (re)started, so a
//! frame that comes late lands where it should be, not one step further.
//! Pure: no Smithay types.

use std::time::Instant;

/// How stiff and how damped a spring is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Params {
    /// The undamped angular frequency (rad/s): higher is faster.
    pub omega: f64,
    /// The damping ratio: 1 settles without overshooting, below 1 overshoots
    /// a little (a "spring" feel), above 1 creeps.
    pub zeta: f64,
}

/// The house springs: every window moves on one of these two.
impl Params {
    /// A window following a finger or settling into its place: quick, with a
    /// hint of overshoot (settles in ~300 ms).
    pub const SNAPPY: Params = Params { omega: 26.0, zeta: 0.82 };
    /// A window opening or going home (settles in ~350 ms, no overshoot).
    pub const SMOOTH: Params = Params { omega: 20.0, zeta: 1.0 };

    /// The same spring for someone who wants less motion: there within a
    /// frame or two, never past its target.
    fn at_once(self) -> Params {
        Params { omega: 600.0, zeta: 1.0 }
    }
}

/// One value on a spring.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Spring {
    /// Where it started (at `start`) and how fast it was going then.
    from: f64,
    velocity: f64,
    /// Where it is going.
    pub to: f64,
    start: Instant,
    params: Params,
    /// The speed of the finger it hangs on ([`Spring::follow`]), as of
    /// `start`; it fades while the finger stands still.
    hand: f64,
}

/// A finger's speed is averaged over about this long (s).
const HAND_SECONDS: f64 = 0.03;
/// Let go towards its target, a spring takes at most this much of the finger's
/// speed (as a share of its frequency times the way to go): more would carry
/// it past the target by more than a hint.
const HAND_LIMIT: f64 = 0.8;

/// Below these it counts as at rest.
const REST_DISTANCE: f64 = 0.25;
const REST_SPEED: f64 = 2.0;

impl Spring {
    /// A spring at rest at `value`.
    pub fn at(value: f64, now: Instant, params: Params) -> Self {
        Spring { from: value, velocity: 0.0, to: value, start: now, params, hand: 0.0 }
    }

    /// A spring going from `from` to `to`, starting now at rest.
    pub fn new(from: f64, to: f64, now: Instant, params: Params) -> Self {
        Spring { from, velocity: 0.0, to, start: now, params, hand: 0.0 }
    }

    /// Value and speed `t` seconds after the start.
    fn eval(&self, t: f64) -> (f64, f64) {
        let params = if crate::look::less_motion() { self.params.at_once() } else { self.params };
        self.eval_with(params, t)
    }

    fn eval_with(&self, Params { omega, zeta }: Params, t: f64) -> (f64, f64) {
        let x0 = self.from - self.to;
        let v0 = self.velocity;
        let t = t.max(0.0);
        if zeta >= 1.0 {
            // Critically damped (or treated as such above 1).
            let c2 = v0 + omega * x0;
            let e = (-omega * t).exp();
            let x = (x0 + c2 * t) * e;
            let v = (c2 - omega * (x0 + c2 * t)) * e;
            (self.to + x, v)
        } else {
            let wd = omega * (1.0 - zeta * zeta).sqrt();
            let c2 = (v0 + zeta * omega * x0) / wd;
            let e = (-zeta * omega * t).exp();
            let (s, c) = (wd * t).sin_cos();
            let x = e * (x0 * c + c2 * s);
            let v = e * ((c2 * wd - zeta * omega * x0) * c - (x0 * wd + zeta * omega * c2) * s);
            (self.to + x, v)
        }
    }

    fn since(&self, now: Instant) -> f64 {
        now.saturating_duration_since(self.start).as_secs_f64()
    }

    /// Where it is at `now`.
    pub fn value(&self, now: Instant) -> f64 {
        self.eval(self.since(now)).0
    }

    /// Whether it has come to rest at its target.
    pub fn done(&self, now: Instant) -> bool {
        let (x, v) = self.eval(self.since(now));
        (x - self.to).abs() < REST_DISTANCE && v.abs() < REST_SPEED
    }

    /// Go somewhere else from where it is now, keeping its speed.
    pub fn retarget(&mut self, to: f64, now: Instant) {
        if (to - self.to).abs() < f64::EPSILON {
            return;
        }
        self.steer(to, now, self.params);
    }

    /// The finger's speed now.
    fn hand_at(&self, now: Instant) -> f64 {
        self.hand * (-self.since(now) / HAND_SECONDS).exp()
    }

    /// A finger moved it by as much as `to` differs from the last target: it
    /// moves that much at once (no lag). What was left of the way to the
    /// finger goes on closing on the spring.
    pub fn follow(&mut self, to: f64, now: Instant) {
        let (x, v) = self.eval(self.since(now));
        let moved = to - self.to;
        let hand = self.hand_at(now) + moved / HAND_SECONDS;
        *self = Spring { from: x + moved, velocity: v, to, start: now, params: self.params, hand };
    }

    /// Go to `to` from where it is now, keeping its speed (the finger's, if it
    /// hung on one), as a spring of `params` from now on.
    pub fn steer(&mut self, to: f64, now: Instant, params: Params) {
        let (x, v) = self.eval(self.since(now));
        let hand = self.hand_at(now);
        let v = if hand != 0.0 {
            let (way, limit) = (to - x, v.abs().max(HAND_LIMIT * params.omega * (to - x).abs()));
            let v = v + hand;
            if v * way > 0.0 {
                v.clamp(-limit, limit)
            } else {
                v
            }
        } else {
            v
        };
        *self = Spring { from: x, velocity: v, to, start: now, params, hand: 0.0 };
    }

    /// This spring times `k`, plus `other` times `m` (both evaluated `now`):
    /// value, speed and target, as a spring of this one's kind.
    fn blend(&self, k: f64, other: &Spring, m: f64, now: Instant) -> Spring {
        let (a, va) = self.eval(self.since(now));
        let (b, vb) = other.eval(other.since(now));
        Spring {
            from: a * k + b * m,
            velocity: va * k + vb * m,
            to: self.to * k + other.to * m,
            start: now,
            params: self.params,
            hand: self.hand_at(now) * k + other.hand_at(now) * m,
        }
    }

    /// Jump to `value` and stay there.
    pub fn set(&mut self, value: f64, now: Instant) {
        *self = Spring::at(value, now, self.params);
    }
}

/// A rectangle (x, y, w, h) on four springs.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RectSpring {
    parts: [Spring; 4],
}

impl RectSpring {
    /// From `from` to `to`, starting now.
    pub fn new(from: (f64, f64, f64, f64), to: (f64, f64, f64, f64), now: Instant, params: Params) -> Self {
        let f = [from.0, from.1, from.2, from.3];
        let t = [to.0, to.1, to.2, to.3];
        RectSpring { parts: std::array::from_fn(|i| Spring::new(f[i], t[i], now, params)) }
    }

    /// Where it is now.
    pub fn value(&self, now: Instant) -> (f64, f64, f64, f64) {
        let v: [f64; 4] = std::array::from_fn(|i| self.parts[i].value(now));
        (v[0], v[1], v[2], v[3].max(0.0))
    }

    /// Where it is going.
    pub fn target(&self) -> (f64, f64, f64, f64) {
        (self.parts[0].to, self.parts[1].to, self.parts[2].to, self.parts[3].to)
    }

    /// Go somewhere else, keeping the speed.
    pub fn retarget(&mut self, to: (f64, f64, f64, f64), now: Instant) {
        let t = [to.0, to.1, to.2, to.3];
        for (part, to) in self.parts.iter_mut().zip(t) {
            part.retarget(to, now);
        }
    }

    /// On a finger ([`Spring::follow`]).
    pub fn follow(&mut self, to: (f64, f64, f64, f64), now: Instant) {
        let t = [to.0, to.1, to.2, to.3];
        for (part, to) in self.parts.iter_mut().zip(t) {
            part.follow(to, now);
        }
    }

    /// Go somewhere else as a spring of `params`, keeping the speed.
    pub fn steer(&mut self, to: (f64, f64, f64, f64), now: Instant, params: Params) {
        let t = [to.0, to.1, to.2, to.3];
        for (part, to) in self.parts.iter_mut().zip(t) {
            part.steer(to, now, params);
        }
    }

    /// The spring of a part of this rectangle: `share` is where the part is
    /// in it (x, y, w, h as shares of its width and height). A split's half
    /// or a dialog goes on by itself from a picture they were carried in
    /// together, at its place and its speed.
    pub fn part(&self, share: (f64, f64, f64, f64), now: Instant) -> RectSpring {
        let [x, y, w, h] = &self.parts;
        RectSpring {
            parts: [
                x.blend(1.0, w, share.0, now),
                y.blend(1.0, h, share.1, now),
                w.blend(share.2, w, 0.0, now),
                h.blend(share.3, h, 0.0, now),
            ],
        }
    }

    /// The other way round: the whole's spring, from the one of its part at
    /// `share` ([`Self::part`]).
    pub fn whole(&self, share: (f64, f64, f64, f64), now: Instant) -> RectSpring {
        let (kw, kh) = (1.0 / share.2.max(0.01), 1.0 / share.3.max(0.01));
        let [x, y, w, h] = &self.parts;
        RectSpring {
            parts: [
                x.blend(1.0, w, -share.0 * kw, now),
                y.blend(1.0, h, -share.1 * kh, now),
                w.blend(kw, w, 0.0, now),
                h.blend(kh, h, 0.0, now),
            ],
        }
    }

    /// At rest at its target.
    pub fn done(&self, now: Instant) -> bool {
        self.parts.iter().all(|p| p.done(now))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn less_motion_is_there_in_two_frames_and_not_past_it() {
        for params in [Params::SNAPPY, Params::SMOOTH] {
            let s = Spring::new(0.0, 500.0, Instant::now(), params);
            assert!((s.eval_with(params.at_once(), 0.0).0).abs() < 1e-9);
            assert!((s.eval_with(params.at_once(), 0.0222).0 - 500.0).abs() < 1.0);
            assert!((0..50).all(|ms| s.eval_with(params.at_once(), ms as f64 / 1000.0).0 <= 500.0));
        }
    }
    use std::time::Duration;

    fn at(start: Instant, ms: u64) -> Instant {
        start + Duration::from_millis(ms)
    }

    #[test]
    fn a_spring_starts_where_it_is_and_settles_on_its_target() {
        let t0 = Instant::now();
        for params in [Params::SNAPPY, Params::SMOOTH] {
            let s = Spring::new(0.0, 100.0, t0, params);
            assert!((s.value(t0) - 0.0).abs() < 1e-9);
            assert!(!s.done(t0));
            // Most of the way within ~150 ms, at rest by 600 ms.
            assert!(s.value(at(t0, 150)) > 70.0, "{params:?}");
            assert!(s.done(at(t0, 600)), "{params:?}");
            assert!((s.value(at(t0, 2000)) - 100.0).abs() < 0.01);
        }
    }

    #[test]
    fn the_snappy_spring_overshoots_a_little_the_smooth_one_not() {
        let t0 = Instant::now();
        let snappy = Spring::new(0.0, 100.0, t0, Params::SNAPPY);
        let smooth = Spring::new(0.0, 100.0, t0, Params::SMOOTH);
        let peak = |s: &Spring| (0..800).map(|ms| s.value(at(t0, ms))).fold(f64::MIN, f64::max);
        let p = peak(&snappy);
        assert!(p > 100.0 && p < 103.0, "overshoot {p}");
        assert!(peak(&smooth) <= 100.0 + 1e-9);
    }

    #[test]
    fn retargeting_keeps_the_place_and_the_speed() {
        let t0 = Instant::now();
        let mut s = Spring::new(0.0, 100.0, t0, Params::SNAPPY);
        let mid = at(t0, 60);
        let before = s.value(mid);
        let before_next = s.value(at(t0, 61));
        s.retarget(-50.0, mid);
        // No jump at the moment of the retarget...
        assert!((s.value(mid) - before).abs() < 1e-9);
        // ...and it keeps moving the way it went for an instant.
        assert!(s.value(at(t0, 61)) > before - 1e-6);
        assert!((s.value(at(t0, 61)) - before_next).abs() < 2.0);
        assert!((s.value(at(t0, 2000)) + 50.0).abs() < 0.01);
    }

    #[test]
    fn a_dropped_picture_grows_from_the_first_frame_and_can_be_picked_up_again() {
        // crate::windrag: the carried picture's spring IS the flight (it is
        // retargeted at the lift, not replaced), and a finger picking the
        // window up again across the hinge retargets the flight back.
        let t0 = Instant::now();
        let ghost = (580.0, 120.0, 296.0, 390.0); // 55 % on the other panel
        let place = (564.0, 30.0, 538.0, 709.0); // that panel's room
        let mut r = RectSpring::new(ghost, ghost, t0, Params::SNAPPY);
        let lift = at(t0, 400);
        let before = r.value(lift);
        r.retarget(place, lift);
        let same = |a: (f64, f64, f64, f64), b: (f64, f64, f64, f64)| {
            [a.0 - b.0, a.1 - b.1, a.2 - b.2, a.3 - b.3].iter().all(|d| d.abs() < 1e-9)
        };
        // No jump at the lift, and one 90 Hz frame later it is growing.
        assert!(same(r.value(lift), before));
        let first = r.value(at(t0, 411));
        assert!(first.2 > before.2 + 5.0 && first.3 > before.3 + 5.0, "{first:?}");
        // Most of the way in 100 ms, in its place well within 600 ms.
        let mid = r.value(at(t0, 500));
        assert!(mid.2 > 296.0 + 0.7 * (538.0 - 296.0), "{mid:?}");
        assert!(r.done(at(t0, 1000)));
        // Picked up again 200 ms after the lift: from where it has got to.
        let mut again = RectSpring::new(ghost, ghost, t0, Params::SNAPPY);
        again.retarget(place, lift);
        let pick = at(t0, 600);
        let there = again.value(pick);
        again.retarget(ghost, pick);
        assert!(same(again.value(pick), there));
        assert!(again.value(at(t0, 1400)).2 < 296.0 + 1.0);
    }

    #[test]
    fn a_spring_at_rest_is_done() {
        let t0 = Instant::now();
        let mut s = Spring::at(5.0, t0, Params::SMOOTH);
        assert!(s.done(t0));
        s.set(9.0, t0);
        assert_eq!(s.value(at(t0, 10)), 9.0);
    }

    #[test]
    fn rectangles_move_on_four_springs() {
        let t0 = Instant::now();
        let mut r = RectSpring::new((0.0, 0.0, 100.0, 100.0), (50.0, 60.0, 200.0, 300.0), t0, Params::SMOOTH);
        assert_eq!(r.value(t0), (0.0, 0.0, 100.0, 100.0));
        assert!(r.done(at(t0, 1000)));
        let end = r.value(at(t0, 1000));
        assert!((end.0 - 50.0).abs() < 0.3 && (end.3 - 300.0).abs() < 0.3);
        r.retarget((0.0, 0.0, 10.0, 10.0), at(t0, 1000));
        assert_eq!(r.target(), (0.0, 0.0, 10.0, 10.0));
        assert!(!r.done(at(t0, 1000)));
    }

    #[test]
    fn steering_changes_the_spring_without_a_jump() {
        let t0 = Instant::now();
        let mut s = Spring::new(0.0, 100.0, t0, Params::SNAPPY);
        let t = at(t0, 60);
        let (x, v) = s.eval(s.since(t));
        s.steer(40.0, t, Params::SMOOTH);
        let (x2, v2) = s.eval(s.since(t));
        assert!((x - x2).abs() < 1e-9 && (v - v2).abs() < 1e-6);
        assert!(s.done(at(t0, 660)));
    }

    #[test]
    fn on_a_finger_it_is_where_the_finger_is() {
        let t0 = Instant::now();
        let mut s = Spring::new(0.0, 30.0, t0, Params::SNAPPY);
        // Taken up 30 px late: the gap closes while the finger goes on...
        for i in 1..=60u64 {
            let t = at(t0, i * 8);
            let gap = s.to - s.value(t);
            s.follow(30.0 + i as f64 * 8.0, t);
            assert!((s.to - s.value(t) - gap).abs() < 1e-9);
        }
        // ...and then there is none, however fast it goes.
        assert!((s.value(at(t0, 480)) - (30.0 + 480.0)).abs() < 0.3);
        // The finger stands still: at rest at once, no frames.
        assert!(s.done(at(t0, 481)));
        assert!((s.value(at(t0, 600)) - 510.0).abs() < 0.3);
    }

    /// A spring at 0 that a finger has moved to `x` at `speed`, let go for
    /// `to`: its values every ms.
    fn thrown(x: f64, speed: f64, wait_ms: u64, to: f64) -> Vec<f64> {
        let t0 = Instant::now();
        let mut s = Spring::at(x - speed * 0.2, t0, Params::SNAPPY);
        for i in 1..=25u64 {
            s.follow(x - speed * (0.2 - i as f64 * 0.008), at(t0, i * 8));
        }
        let up = at(t0, 200 + wait_ms);
        s.steer(to, up, Params::SNAPPY);
        (0..900).map(|ms| s.value(up + Duration::from_millis(ms))).collect()
    }

    #[test]
    fn let_go_it_keeps_the_fingers_speed() {
        // The first ms goes on at about the finger's speed (1000 px/s).
        let path = thrown(100.0, 1000.0, 4, 500.0);
        assert!((path[0] - 100.0).abs() < 1e-6);
        assert!((0.8..1.6).contains(&(path[1] - path[0])), "{}", path[1] - path[0]);
        // Thrown away from where it goes: on a little, then back.
        let back = thrown(100.0, 1000.0, 4, 0.0);
        let far = back.iter().cloned().fold(f64::MIN, f64::max);
        assert!((105.0..125.0).contains(&far), "{far}");
        assert!(back[899].abs() < 0.3);
        // A finger that stood still before it lifted gives none.
        let still = thrown(100.0, 1000.0, 200, 500.0);
        assert!(still[1] - still[0] < 0.5, "{}", still[1] - still[0]);
    }

    #[test]
    fn a_throw_overshoots_by_a_hint_at_most() {
        for speed in [0.0, 500.0, 2000.0, 8000.0] {
            for way in [20.0, 100.0, 500.0] {
                let far = thrown(0.0, speed, 4, way).into_iter().fold(f64::MIN, f64::max);
                assert!(far < way * 1.05 + 0.5, "{speed} px/s over {way}: {far}");
            }
        }
    }

    #[test]
    fn a_part_of_a_picture_goes_on_at_its_place_and_speed_and_back() {
        let t0 = Instant::now();
        let whole =
            RectSpring::new((0.0, 0.0, 400.0, 800.0), (600.0, 100.0, 200.0, 400.0), t0, Params::SNAPPY);
        let share = (0.5, 0.25, 0.5, 0.75);
        let t = at(t0, 70);
        let part = whole.part(share, t);
        for ms in [70, 100, 400, 900] {
            let (w, p) = (whole.value(at(t0, ms)), part.value(at(t0, ms)));
            assert!((p.0 - (w.0 + 0.5 * w.2)).abs() < 1e-6);
            assert!((p.1 - (w.1 + 0.25 * w.3)).abs() < 1e-6);
            assert!((p.2 - 0.5 * w.2).abs() < 1e-6 && (p.3 - 0.75 * w.3).abs() < 1e-6);
        }
        let back = part.whole(share, t);
        for ms in [70, 200] {
            let (a, b) = (whole.value(at(t0, ms)), back.value(at(t0, ms)));
            assert!((a.0 - b.0).abs() < 1e-6 && (a.3 - b.3).abs() < 1e-6);
        }
    }
}
