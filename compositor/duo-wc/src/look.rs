//! The colours: the palette and the style picked in Settings > Appearance,
//! from the file the shell and Settings read, `~/.config/duo2/look.conf`
//! and `scheme` beside it (`palette = green|blue|amber|burgundy|grey`). What duo-wc draws itself (a
//! carried window's target and the span pad, the back arrow, the overview's
//! frames, the divider's handle, laptop mode's keys) takes its colour here.
//!
//! The file is replaced whole when a setting changes, so its directory is
//! watched (inotify in the event loop: nothing runs while nothing changes)
//! and the file read again at each change there.
//!
//! The reading of the file and the colours are pure; [`accent`] is the one
//! in force.

use std::io::Read;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};

use smithay::backend::renderer::utils::CommitCounter;
use smithay::reexports::calloop::generic::Generic;
use smithay::reexports::calloop::{Interest, LoopHandle, Mode, PostAction};
use tracing::{debug, info, warn};

use crate::state::DuoWc;

/// The palettes of Settings > Appearance.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Palette {
    #[default]
    Green,
    Blue,
    Amber,
    Burgundy,
    Grey,
}

impl Palette {
    const ALL: [Palette; 5] =
        [Palette::Green, Palette::Blue, Palette::Amber, Palette::Burgundy, Palette::Grey];

    /// Its name in the file.
    pub fn name(self) -> &'static str {
        match self {
            Palette::Green => "green",
            Palette::Blue => "blue",
            Palette::Amber => "amber",
            Palette::Burgundy => "burgundy",
            Palette::Grey => "grey",
        }
    }

    /// Its accent in the dark or the light style, 0xRRGGBB: the role `accent`
    /// of the shell's tables (shell/duo-shell/duoshell/look.py), which have
    /// to say the same (its tests compare them).
    pub const fn accent(self, light: bool) -> u32 {
        match (self, light) {
            (Palette::Green, false) => 0xa9dcc6,
            (Palette::Green, true) => 0x1f6b55,
            (Palette::Blue, false) => 0xaed2ff,
            (Palette::Blue, true) => 0x315d95,
            (Palette::Amber, false) => 0xe6ca9d,
            (Palette::Amber, true) => 0x775614,
            (Palette::Burgundy, false) => 0xfeb9c7,
            (Palette::Burgundy, true) => 0x8e3e54,
            (Palette::Grey, false) => 0xcccfce,
            (Palette::Grey, true) => 0x5a5d5c,
        }
    }

    /// Its ground, the role `bg`.
    pub const fn ground(self, light: bool) -> u32 {
        match (self, light) {
            (Palette::Green, false) => 0x0d1b18,
            (Palette::Green, true) => 0xeef4f1,
            (Palette::Blue, false) => 0x101823,
            (Palette::Blue, true) => 0xeef3f9,
            (Palette::Amber, false) => 0x1d170c,
            (Palette::Amber, true) => 0xf5f2ec,
            (Palette::Burgundy, false) => 0x231216,
            (Palette::Burgundy, true) => 0xf9f0f1,
            (Palette::Grey, false) => 0x171818,
            (Palette::Grey, true) => 0xf2f2f2,
        }
    }

    /// The palette a look.conf names, read as the shell reads it: `#` starts
    /// a comment, the last known name counts, anything else is the default.
    pub fn parse(text: &str) -> Palette {
        let mut palette = Palette::default();
        for line in text.lines() {
            let line = line.split('#').next().unwrap_or_default();
            let Some((key, value)) = line.split_once('=') else {
                continue;
            };
            let value = value.trim().to_lowercase();
            if key.trim() == "palette" {
                palette = Palette::ALL.into_iter().find(|p| p.name() == value).unwrap_or(palette);
            }
        }
        palette
    }
}

/// Whether look.conf asks for less motion (`motion = less`).
fn parse_less_motion(text: &str) -> bool {
    let mut less = false;
    for line in text.lines() {
        let line = line.split('#').next().unwrap_or_default();
        if let Some((key, value)) = line.split_once('=') {
            if key.trim() == "motion" {
                less = match value.trim().to_lowercase().as_str() {
                    "less" => true,
                    "full" => false,
                    _ => less,
                };
            }
        }
    }
    less
}

/// 0xRRGGBB as straight RGBA.
fn rgba(rgb: u32) -> [f32; 4] {
    let [_, r, g, b] = rgb.to_be_bytes();
    [r as f32 / 255.0, g as f32 / 255.0, b as f32 / 255.0, 1.0]
}

static ACCENT: AtomicU32 = AtomicU32::new(Palette::Green.accent(false));
static GROUND: AtomicU32 = AtomicU32::new(Palette::Green.ground(false));
static CHANGES: AtomicUsize = AtomicUsize::new(0);
static LIGHT: AtomicBool = AtomicBool::new(false);
static LESS_MOTION: AtomicBool = AtomicBool::new(false);

/// Whether things are to be in their place at once (Settings > Appearance >
/// Less motion): the springs are then too quick to see, and the picture does
/// not turn with the phone.
pub fn less_motion() -> bool {
    LESS_MOTION.load(Ordering::Relaxed)
}

/// The accent in force, straight RGBA ([`crate::fx::premul`] for a
/// see-through one).
pub fn accent() -> [f32; 4] {
    rgba(ACCENT.load(Ordering::Relaxed))
}

/// The accent in force as bytes: R, G, B.
pub fn accent_rgb() -> [u8; 3] {
    let [_, r, g, b] = ACCENT.load(Ordering::Relaxed).to_be_bytes();
    [r, g, b]
}

/// The palette's ground in force: behind the overview and laptop mode's keys.
pub fn ground() -> [f32; 4] {
    rgba(GROUND.load(Ordering::Relaxed))
}

/// For a plain element in one of these colours: another one, another commit.
pub fn commit() -> CommitCounter {
    CHANGES.load(Ordering::Relaxed).into()
}

/// A quiet surface on the ground, premultiplied: a veil of white in the dark
/// style, of black in the light one.
pub fn veil(alpha: f32) -> [f32; 4] {
    let c = if LIGHT.load(Ordering::Relaxed) { 0.0 } else { alpha };
    [c, c, c, alpha]
}

/// `veil` over the ground, opaque.
pub fn raised(alpha: f32) -> [f32; 4] {
    let (g, v) = (ground(), veil(alpha));
    [0, 1, 2, 3].map(|i| if i == 3 { 1.0 } else { g[i] * (1.0 - alpha) + v[i] })
}

/// The directory of look.conf, from `XDG_CONFIG_HOME` and `HOME`.
fn config_dir(xdg: Option<PathBuf>, home: Option<PathBuf>) -> Option<PathBuf> {
    let set = |p: &PathBuf| !p.as_os_str().is_empty();
    let base = xdg.filter(set).or_else(|| home.filter(set).map(|h| h.join(".config")))?;
    Some(base.join("duo2"))
}

/// The start of a small file; empty when there is none.
fn read(file: &Path) -> String {
    let mut text = Vec::new();
    // A plain file only (nothing the event loop could wait on).
    if std::fs::metadata(file).map(|m| m.is_file()).unwrap_or(false) {
        if let Err(err) = std::fs::File::open(file).and_then(|f| f.take(65536).read_to_end(&mut text)) {
            debug!(?err, ?file, "not read");
        }
    }
    String::from_utf8_lossy(&text).into_owned()
}

/// Read look.conf and the style beside it (`scheme`: the word `light` or
/// `dark`, written by duo-appearance) and put their colours in force.
/// Whether that changed them.
fn load(dir: &Path) -> bool {
    let file = read(&dir.join("look.conf"));
    let palette = Palette::parse(&file);
    LESS_MOTION.store(parse_less_motion(&file), Ordering::Relaxed);
    let light = read(&dir.join("scheme")).trim() == "light";
    let accent = ACCENT.swap(palette.accent(light), Ordering::Relaxed) != palette.accent(light);
    let ground = GROUND.swap(palette.ground(light), Ordering::Relaxed) != palette.ground(light);
    LIGHT.store(light, Ordering::Relaxed);
    if accent || ground {
        CHANGES.fetch_add(1, Ordering::Relaxed);
        info!(palette = palette.name(), light, "colours");
    }
    accent || ground
}

/// An inotify descriptor on what changes in `dir`.
fn watch_dir(dir: &Path) -> std::io::Result<OwnedFd> {
    use std::os::unix::ffi::OsStrExt;
    let path = std::ffi::CString::new(dir.as_os_str().as_bytes())?;
    // SAFETY: a plain system call; the descriptor it returns is ours alone.
    let fd = unsafe { libc::inotify_init1(libc::IN_CLOEXEC | libc::IN_NONBLOCK) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    // SAFETY: just opened, owned by nobody else.
    let fd = unsafe { OwnedFd::from_raw_fd(fd) };
    let what = libc::IN_CLOSE_WRITE | libc::IN_MOVED_TO | libc::IN_MOVED_FROM | libc::IN_DELETE;
    // SAFETY: the path is a NUL-terminated string that outlives the call.
    if unsafe { libc::inotify_add_watch(fd.as_raw_fd(), path.as_ptr(), what) } < 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(fd)
}

/// Take what the kernel has queued (which file changed does not matter: they
/// are small, and their directory seldom changes).
fn drain(fd: &OwnedFd) {
    let mut buffer = [0u8; 4096];
    // SAFETY: reads at most the buffer's length into it; non-blocking.
    while unsafe { libc::read(fd.as_raw_fd(), buffer.as_mut_ptr().cast(), buffer.len()) } > 0 {}
}

/// Read look.conf, and again whenever it changes.
pub fn start(handle: &LoopHandle<'static, DuoWc>) {
    let env = |name: &str| std::env::var_os(name).map(PathBuf::from);
    let Some(dir) = config_dir(env("XDG_CONFIG_HOME"), env("HOME")) else {
        return;
    };
    // There before the first setting is written, or it could not be watched.
    if let Err(err) = std::fs::create_dir_all(&dir) {
        debug!(?err, "no directory for look.conf");
    }
    let watch = watch_dir(&dir);
    // After the watch: a change in between is seen by one or the other.
    load(&dir);
    let fd = match watch {
        Ok(fd) => fd,
        Err(err) => {
            warn!(?err, "look.conf is not watched: a new accent colour comes with the next start");
            return;
        }
    };
    let source = Generic::new(fd, Interest::READ, Mode::Level);
    let inserted = handle.insert_source(source, move |_, fd, state| {
        drain(fd);
        if load(&dir) {
            state.queue_redraw_all();
        }
        Ok(PostAction::Continue)
    });
    if let Err(err) = inserted {
        warn!(?err, "look.conf is not watched");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_palette_is_read_as_the_shell_reads_it() {
        for p in Palette::ALL {
            assert_eq!(Palette::parse(&format!("palette = {}\n", p.name())), p);
        }
        let file = "# OpenDuo: Settings > Appearance\npalette = burgundy\nicons = circle\ndock = same\n";
        assert_eq!(Palette::parse(file), Palette::Burgundy);
        assert_eq!(Palette::parse("  palette=  BLUE  # mine"), Palette::Blue);
        // The last one counts, unless nobody knows it.
        assert_eq!(Palette::parse("palette = amber\npalette = grey"), Palette::Grey);
        assert_eq!(Palette::parse("palette = amber\npalette = pink"), Palette::Amber);
    }

    #[test]
    fn less_motion_is_asked_for_by_name() {
        for (text, less) in [
            ("", false),
            ("palette = blue\nmotion = less\n", true),
            ("motion = full", false),
            (" motion=LESS # mine", true),
            ("# motion = less", false),
            ("motion = less\nmotion = none", true),
            ("motion = less\nmotion = full", false),
        ] {
            assert_eq!(parse_less_motion(text), less, "{text:?}");
        }
    }

    #[test]
    fn anything_else_is_green() {
        for text in
            ["", "palette", "palette =", "palette = pink", "# palette = blue", "icons = blue", "=\n=="]
        {
            assert_eq!(Palette::parse(text), Palette::Green, "{text:?}");
        }
    }

    #[test]
    fn the_accents_are_light_enough_to_see_and_all_different() {
        let mut seen = Vec::new();
        for p in Palette::ALL {
            let [r, g, b, a] = rgba(p.accent(false));
            assert_eq!(a, 1.0);
            assert!(0.2126 * r + 0.7152 * g + 0.0722 * b > 0.7, "{}", p.name());
            assert!(!seen.contains(&p.accent(false)));
            seen.push(p.accent(false));
        }
        assert_eq!(rgba(0xff0033), [1.0, 0.0, 0.2, 1.0]);
    }

    #[test]
    fn the_file_is_where_the_shell_writes_it() {
        let p = |s: &str| Some(PathBuf::from(s));
        assert_eq!(config_dir(None, p("/home/me")), p("/home/me/.config/duo2"));
        assert_eq!(config_dir(p(""), p("/home/me")), p("/home/me/.config/duo2"));
        assert_eq!(config_dir(p("/cfg"), p("/home/me")), p("/cfg/duo2"));
        assert_eq!(config_dir(None, None), None);
    }

    #[test]
    fn a_replaced_file_is_noticed_and_read() {
        let dir = std::env::temp_dir().join(format!("duo-wc-look-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("look.conf");
        let fd = watch_dir(&dir).unwrap();
        let ready = || {
            let mut poll = libc::pollfd { fd: fd.as_raw_fd(), events: libc::POLLIN, revents: 0 };
            // SAFETY: one valid pollfd; returns at once.
            unsafe { libc::poll(&mut poll, 1, 0) > 0 }
        };
        assert!(!ready());
        // As Settings does it: written beside it, renamed over it.
        let tmp = dir.join("look.conf.1.tmp");
        std::fs::write(&tmp, "palette = amber\n").unwrap();
        std::fs::rename(&tmp, &file).unwrap();
        assert!(ready());
        drain(&fd);
        assert!(!ready());
        assert!(load(&dir));
        assert_eq!(accent_rgb(), [0xe6, 0xca, 0x9d]);
        assert!(!load(&dir), "the same again: nothing to draw");
        std::fs::write(dir.join("scheme"), "light\n").unwrap();
        assert!(load(&dir));
        assert_eq!(accent(), rgba(Palette::Amber.accent(true)));
        assert_eq!(ground(), rgba(Palette::Amber.ground(true)));
        assert_eq!(veil(0.5), [0.0, 0.0, 0.0, 0.5]);
        assert_eq!(raised(0.0), ground());
        std::fs::remove_file(dir.join("scheme")).unwrap();
        assert!(load(&dir));
        assert_eq!(veil(0.5), [0.5; 4]);
        std::fs::remove_file(&file).unwrap();
        assert!(ready());
        assert!(load(&dir));
        assert_eq!(accent(), rgba(Palette::Green.accent(false)));
        std::fs::remove_dir(&dir).unwrap();
    }
}
