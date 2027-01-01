"""The app grid (the app drawer): every installed app, with a search field,
as a grid of icons or as an alphabetical list with letter headers and an
A-Z index down the right edge (launchermodel.py; the toggle in the header,
or Duo Settings).

Touch and hold an app: its menu (appmenu.py), with "Add to home screen" for
this panel's home screen.

A wlr-layer-shell surface on the top layer of one panel, anchored to all four
edges (it covers the panel below its status bar), keyboard on demand (the
search field takes text; tapping it brings up the on-screen keyboard through
text-input-v3). It opens on the panel it was called from (the bar's button, or
a swipe up from that panel's bottom edge); tapping an app tells duo-wc to put
the next window on this panel (`expect_window`) and starts the app.
"""

import cairo
import gi

gi.require_foreign("cairo")  # python3-gi-cairo: Gdk.Surface.set_input_region
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

from . import appmenu, launchermodel, pairmodel, penscroll  # noqa: E402
from . import apps as applist  # noqa: E402
from .i18n import _  # noqa: E402
from .slide import Slide, follow_push, room_above  # noqa: E402
from .widgets import plates  # noqa: E402

# The index's letters are drawn this far from the panel's right edge; it takes
# a touch up to the edge itself (style.css: padding, not a margin), where a
# thumb lands. duo-wc holds a touch in its edge strip (20 px) back as a
# possible back swipe, but a tap and a scrub there still arrive.
INDEX_EDGE_GAP = 22
WARM_LATE_MS = 1500  # AppGrid.warm gives up without frames


class Tile(Gtk.FlowBoxChild):
    def __init__(self, app, on_launch, on_hold):
        super().__init__()
        self.app = app
        button = Gtk.Button()
        button.add_css_class("tile")
        button.set_can_focus(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        image = plates().app(app.icon, 62)
        label = Gtk.Label(label=app.short)
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(2)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(11)
        label.set_justify(Gtk.Justification.CENTER)
        box.append(image)
        box.append(label)
        button.set_child(box)
        button.update_property([Gtk.AccessibleProperty.LABEL], [app.name])
        button.connect("clicked", lambda _b: on_launch(app))
        appmenu.on_hold(button, lambda: on_hold(self))
        self.button = button
        self.set_child(button)


class ListRow(Gtk.ListBoxRow):
    """One app in the list view: icon and name; tap launches, hold opens
    the app's menu (like a grid tile)."""

    def __init__(self, app, on_launch, on_hold):
        super().__init__()
        self.app = app
        self.letter = launchermodel.letter_of(app.short)
        self.set_activatable(False)
        self.set_selectable(False)
        button = Gtk.Button()
        button.add_css_class("list-app")
        button.set_can_focus(False)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        image = plates().app(app.icon, 40)
        label = Gtk.Label(label=app.name, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_hexpand(True)
        row.append(image)
        row.append(label)
        button.set_child(row)
        button.update_property([Gtk.AccessibleProperty.LABEL], [app.name])
        button.connect("clicked", lambda _b: on_launch(app))
        appmenu.on_hold(button, lambda: on_hold(self))
        self.button = button
        self.set_child(button)


class HeaderRow(Gtk.ListBoxRow):
    """A letter over its section of the list."""

    def __init__(self, letter):
        super().__init__()
        self.app = None
        self.letter = letter
        self.set_activatable(False)
        self.set_selectable(False)
        self.set_can_focus(False)
        label = Gtk.Label(label=letter, xalign=0)
        label.add_css_class("list-letter")
        self.set_child(label)


class AppGrid(Gtk.Window):
    def __init__(self, application, shell, monitor):
        super().__init__(application=application)
        self.shell = shell
        self.monitor = monitor
        self.add_css_class("duo-launcher")
        self.set_decorated(False)

        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-launcher")
        LayerShell.set_layer(self, LayerShell.Layer.TOP)
        penscroll.install(self)  # the pen drags the lists like a finger
        LayerShell.set_monitor(self, monitor)
        for edge in (
            LayerShell.Edge.TOP,
            LayerShell.Edge.BOTTOM,
            LayerShell.Edge.LEFT,
            LayerShell.Edge.RIGHT,
        ):
            LayerShell.set_anchor(self, edge, True)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.ON_DEMAND)

        self.search = Gtk.SearchEntry()
        self.search.set_hexpand(True)
        self.search.set_placeholder_text(_("Search apps"))
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_("Search apps")])
        self.search.connect("search-changed", self._search_changed)
        self.search.connect("activate", self._launch_first)
        self.search.connect("stop-search", lambda _e: self.close_grid())
        # Not focusable until it is tapped: GTK would focus the first
        # focusable widget when the grid maps (the keyboard flashing up).
        self._search_focusable(False)
        tap = Gtk.GestureClick()
        tap.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        tap.connect("pressed", self._search_tapped)
        self.search.add_controller(tap)

        close = Gtk.Button()
        close.add_css_class("close")
        close.set_child(Gtk.Image.new_from_icon_name("window-close-symbolic"))
        close.set_tooltip_text(_("Close"))
        close.update_property([Gtk.AccessibleProperty.LABEL], [_("Close")])
        close.set_can_focus(False)
        close.connect("clicked", lambda _b: self.close_grid())

        # Grid <-> list (launchermodel; Duo Settings has it too).
        self.view_button = Gtk.Button()
        self.view_button.add_css_class("close")
        self.view_button.set_can_focus(False)
        self.view_button.connect(
            "clicked",
            lambda _b: self.set_view("grid" if self.view == "list" else "list", save=True),
        )

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.add_css_class("search-row")
        row.append(self.search)
        row.append(self.view_button)
        row.append(close)

        self.flow = Gtk.FlowBox()
        self.flow.set_homogeneous(True)
        self.flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flow.set_min_children_per_line(3)
        self.flow.set_max_children_per_line(8)
        self.flow.set_valign(Gtk.Align.START)
        self.flow.set_filter_func(self._filter)
        self.flow.set_sort_func(self._sort)

        self.empty = Gtk.Label(label=_("No apps found"))
        self.empty.add_css_class("empty")
        self.empty.set_visible(False)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.flow)
        content.append(self.empty)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_kinetic_scrolling(True)
        scroll.set_child(content)
        self.scroll = scroll

        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(150)
        self.stack.add_named(scroll, "grid")
        self.stack.add_named(self._list_view(), "list")

        # It comes up and goes as one sheet (slide.py), nothing restyled.
        self.closing = False
        self.slide = Slide("bottom")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("sheet")
        box.set_hexpand(True)
        box.set_vexpand(True)
        self.pick_title = Gtk.Label(xalign=0, visible=False)
        self.pick_title.add_css_class("pick-title")
        self.pick_title.set_wrap(True)
        box.append(self.pick_title)
        box.append(row)
        box.append(self.stack)
        self.slide.append(box)
        self.set_child(self.slide)
        # A swipe down from the top of its list closes it.
        follow_push(self.slide, self._room, self._caught, self.close_grid, self._come_in)
        self.view = None
        self.set_view(launchermodel.read_view())

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

        self.query = ""
        self.picking = None  # (who is not offered, callback): open_grid's `pick`
        self.warmed, self.warming, self.warm_tick = False, None, None
        self.populate()
        self.realize()  # the surface and its renderer, not at the first swipe

    def connector(self):
        return self.monitor.get_connector()

    # -- the list view ------------------------------------------------------------

    def _list_view(self):
        self.listbox = Gtk.ListBox()
        self.listbox.add_css_class("app-list")
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.set_filter_func(self._list_filter)
        self.list_scroll = Gtk.ScrolledWindow()
        self.list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list_scroll.set_vexpand(True)
        self.list_scroll.set_hexpand(True)
        self.list_scroll.set_kinetic_scrolling(True)
        self.list_scroll.set_child(self.listbox)
        # Laid out anew (other apps, the keyboard up, the panel turned).
        self.room_timer = None
        self.list_scroll.get_vadjustment().connect("changed", lambda _a: self._room_later())
        self.list_headers, self.list_order, self.list_letters = {}, [], set()
        self.list_empty = Gtk.Label(label=_("No apps found"))
        self.list_empty.add_css_class("empty")
        self.list_empty.set_valign(Gtk.Align.START)
        self.list_empty.set_visible(False)

        # The A-Z index: tap or scrub, the list jumps to the letter.
        self.index = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True)
        self.index.add_css_class("az-index")
        self.index_labels = {}
        for letter in launchermodel.INDEX:
            label = Gtk.Label(label=letter)
            label.add_css_class("az-letter")
            label.set_vexpand(True)
            label.set_margin_end(INDEX_EDGE_GAP)
            self.index.append(label)
            self.index_labels[letter] = label
        scrub = Gtk.GestureDrag()
        scrub.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scrub.connect("drag-begin", self._scrub_begin)
        scrub.connect("drag-update", self._scrub_update)
        scrub.connect("drag-end", self._scrub_end)
        self.index.add_controller(scrub)
        self.scrub_from = 0.0

        # The big letter by the finger while scrubbing.
        self.bubble = Gtk.Label()
        self.bubble.add_css_class("az-bubble")
        self.bubble.set_halign(Gtk.Align.END)
        self.bubble.set_valign(Gtk.Align.START)
        self.bubble.set_margin_end(72)
        self.bubble.set_can_target(False)
        self.bubble.set_visible(False)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        lists = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        lists.set_hexpand(True)
        lists.append(self.list_empty)
        lists.append(self.list_scroll)
        row.append(lists)
        row.append(self.index)
        overlay = Gtk.Overlay()
        overlay.set_child(row)
        overlay.add_overlay(self.bubble)
        return overlay

    def set_view(self, view, save=False):
        """`grid` or `list`; `save`: remembered (launcher.conf)."""
        if view not in launchermodel.VIEWS:
            view = "grid"
        if save:
            try:
                launchermodel.write_view(view)
            except OSError as e:
                print("duo-shell: launcher view: %s" % e, flush=True)
        if view == self.view:
            return
        self.view = view
        self.stack.set_visible_child_name(view)
        self.view_button.set_child(
            Gtk.Image.new_from_icon_name(
                "view-grid-symbolic" if view == "list" else "view-list-symbolic"
            )
        )
        tip = _("Show as a grid") if view == "list" else _("Show as a list")
        self.view_button.set_tooltip_text(tip)
        self.view_button.update_property([Gtk.AccessibleProperty.LABEL], [tip])

    def _list_filter(self, row):
        if row.app is None:
            # Letters only while not searching (the matches are few).
            return not self.query.strip() and row.letter in self.list_letters
        return self._offered(row.app) and applist.matches(self.query, row.app.fields)

    def _scrub_begin(self, gesture, _x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.scrub_from = y
        self._scrub_to(y)

    def _scrub_update(self, _gesture, _dx, dy):
        self._scrub_to(self.scrub_from + dy)

    def _scrub_end(self, _gesture, _dx, _dy):
        self.bubble.set_visible(False)
        for label in self.index_labels.values():
            label.remove_css_class("active")

    def _room_later(self):
        if self.room_timer is None:
            self.room_timer = GLib.idle_add(self._room_below)

    def _room_below(self):
        """Room under the last app, so that every letter's section can stand
        at the top: without it the last few letters all showed the same end
        of the list."""
        self.room_timer = None
        room = 0
        header = self.list_headers.get(self.list_order[-1]) if self.list_order else None
        if header is not None and not self.query.strip():
            ok, bounds = header.compute_bounds(self.listbox)
            if ok:
                room = launchermodel.room_below(
                    self.list_scroll.get_vadjustment().get_page_size(),
                    self.listbox.get_height(),
                    bounds.get_y(),
                )
        if room != self.listbox.get_margin_bottom():
            self.listbox.set_margin_bottom(room)
        return False

    def _letter_under(self, y):
        """The letter drawn nearest to `y` on the index."""
        middles = []
        for letter in self.list_order:
            ok, bounds = self.index_labels[letter].compute_bounds(self.index)
            if ok:
                middles.append((letter, bounds.get_y() + bounds.get_height() / 2))
        return launchermodel.letter_at(y, middles)

    def _scrub_to(self, y):
        height = self.index.get_height()
        target = letter = self._letter_under(y)
        for name, label in self.index_labels.items():
            if name == letter:
                label.add_css_class("active")
            else:
                label.remove_css_class("active")
        self.bubble.set_label(letter or "")
        size = 64
        self.bubble.set_margin_top(int(max(0, min(max(0, height - size), y - size / 2))))
        self.bubble.set_visible(letter is not None)
        header = self.list_headers.get(target)
        if header is None or self.query.strip():
            return
        ok, bounds = header.compute_bounds(self.listbox)
        if ok:
            adj = self.list_scroll.get_vadjustment()
            adj.set_value(
                max(adj.get_lower(), min(bounds.get_y(), adj.get_upper() - adj.get_page_size()))
            )

    def populate(self):
        child = self.flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.flow.remove(child)
            child = nxt
        apps = applist.installed_apps()
        for app in apps:
            self.flow.append(Tile(app, self.launch, self.app_menu))
        # The list: a header over each letter's section.
        child = self.listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.listbox.remove(child)
            child = nxt
        by_short = {}
        for app in apps:
            by_short.setdefault(app.short, []).append(app)
        self.list_headers = {}
        self.list_order = []
        for letter, names in launchermodel.sections([a.short for a in apps]):
            header = HeaderRow(letter)
            self.listbox.append(header)
            self.list_headers[letter] = header
            self.list_order.append(letter)
            seen = set()
            for name in names:
                if name in seen:
                    continue
                seen.add(name)
                for app in by_short.get(name, []):
                    self.listbox.append(ListRow(app, self.launch, self.app_menu))
        # The rows were filtered as they were added, before their letters were
        # known: without this every header stays hidden, and a letter on the
        # index has nowhere to jump to.
        self.list_letters = set(self.list_order)
        self.listbox.invalidate_filter()
        for letter, label in self.index_labels.items():
            label.set_visible(letter in self.list_letters)
        self._room_later()

    def _offered(self, app):
        """Not itself and no other pair, while an app is picked for a pair."""
        return self.picking is None or (
            app.app_id != self.picking[0] and pairmodel.can_pair(app.app_id)
        )

    def _pick_mode(self, pick, title=""):
        if (pick is None) == (self.picking is None) and pick is None:
            return
        self.picking = pick
        self.pick_title.set_label(title)
        self.pick_title.set_visible(pick is not None)
        self.flow.invalidate_filter()
        self.listbox.invalidate_filter()

    def _filter(self, child):
        return self._offered(child.app) and applist.matches(self.query, child.app.fields)

    def _sort(self, a, b):
        ka = (applist.rank(self.query, a.app.name), applist.sort_key(a.app.name))
        kb = (applist.rank(self.query, b.app.name), applist.sort_key(b.app.name))
        return (ka > kb) - (ka < kb)

    def _search_changed(self, entry):
        self.query = entry.get_text()
        self.flow.invalidate_filter()
        self.flow.invalidate_sort()
        self.listbox.invalidate_filter()
        none = self._first_visible() is None
        self.empty.set_visible(none)
        self.list_empty.set_visible(none)
        # The index jumps between letters: not while searching.
        self.index.set_visible(not self.query.strip())

    def _first_visible(self):
        i = 0
        while True:
            child = self.flow.get_child_at_index(i)
            if child is None:
                return None
            if child.get_child_visible() and self._filter(child):
                return child
            i += 1

    def _launch_first(self, _entry):
        child = self._first_visible()
        if child is not None:
            self.launch(child.app)

    def _key(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close_grid()
            return True
        return False

    # -- the first opening, done ahead ------------------------------------------------

    def is_open(self):
        return self.get_visible() and self.warming is None

    def warm(self):
        """On its panel once for two frames, too faint to see, without the
        keyboard and without touches: the surface, the styles, the layout, the
        shaders and the pictures of a first opening, while nothing happens.
        (Building and realizing it ahead leaves all of those for the swipe.)"""
        if self.warmed or self.get_visible():
            return
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        self.slide.place(0.0)
        self.slide.faint, self.slide.faint_frames = True, 0
        self._unfocus()
        self.warming = GLib.timeout_add(WARM_LATE_MS, self._warm_late)
        self.present()
        surface = self.get_surface()
        if surface is not None:
            surface.set_input_region(cairo.Region())
        self.warm_tick = self.slide.add_tick_callback(self._warm_step)

    def _warm_step(self, _widget, _clock):
        if self.slide.faint_frames < 2:
            self.slide.queue_draw()
            return GLib.SOURCE_CONTINUE
        self.warm_tick = None
        self.warmed = True
        self.warm_end()
        return GLib.SOURCE_REMOVE

    def _warm_late(self):
        """No frames came (a dark or a locked panel): another time."""
        self.warming = None
        self.warm_end()
        return False

    def warm_end(self):
        if not self.slide.faint:
            return
        self.slide.faint = False
        if self.warm_tick is not None:
            self.slide.remove_tick_callback(self.warm_tick)
            self.warm_tick = None
        if self.warming is not None:
            GLib.source_remove(self.warming)
            self.warming = None
        self.set_visible(False)
        surface = self.get_surface()
        if surface is not None:
            surface.set_input_region(cairo.Region(cairo.RectangleInt(0, 0, 1 << 14, 1 << 14)))
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.ON_DEMAND)

    def open_grid(self, pick=None, title=""):
        """`pick`: (an app not offered, callback(app)): the app tapped is
        told to the callback instead of started, under the `title`."""
        self.warm_end()
        self._pick_mode(pick, title)
        self.warmed = True
        self.closing = False
        self.set_view(launchermodel.read_view())
        if self.query or self.search.get_text():
            # Only after a search: filtering lays every app out again.
            self.search.set_text("")
            self.query = ""
            self.flow.invalidate_filter()
            self.flow.invalidate_sort()
            self.listbox.invalidate_filter()
            self.empty.set_visible(False)
            self.list_empty.set_visible(False)
            self.index.set_visible(True)
        self.scroll.get_vadjustment().set_value(0)
        self.list_scroll.get_vadjustment().set_value(0)
        # Nothing focused: the keyboard comes up only when the search field
        # is tapped, not every time the grid opens. Before it maps (a focus
        # still on the field would enable its text input as the grid takes
        # the keyboard) and once more after (GTK focuses on map).
        self._unfocus()
        self.present()
        GLib.idle_add(self._unfocus)
        # The rest of the shell hears of it when the sheet stands: the dock
        # under it, the bar's button.
        self._come_in()

    def _come_in(self, speed=0.0):
        if self.get_visible():  # not dark meanwhile
            self.slide.run(1.0, self.shell.grid_changed, speed)

    def _caught(self):
        self.closing = False

    def _room(self, x, _y):
        ok, index = self.index.compute_bounds(self.slide)
        if self.view == "list" and ok and self.index.get_mapped() and x >= index.get_x():
            return float("inf")  # the A-Z index scrubs up and down
        scroll = self.list_scroll if self.view == "list" else self.scroll
        return room_above(scroll.get_vadjustment())

    def _unfocus(self):
        """The search field loses the focus and takes none until tapped.
        A hidden grid kept the field focused (setting it unfocusable does
        not move the focus away): the next open brought the keyboard up for
        a moment, until the idle unfocus took it down again."""
        self._search_focusable(False)
        self.set_focus(None)
        return False

    def _search_focusable(self, on):
        self.search.set_focusable(on)
        delegate = self.search.get_delegate()
        if delegate is not None:
            delegate.set_focusable(on)

    def _search_tapped(self, _gesture, _n, _x, _y):
        self._search_focusable(True)
        delegate = self.search.get_delegate()
        (delegate or self.search).grab_focus()

    def close_grid(self, speed=0.0):
        """Sinks away, then goes."""
        if self.is_open() and not self.closing:
            self.closing = True
            self.shell.close_app_menu(self.connector())
            # The keyboard goes with the grid, and the field stays unfocused
            # for the next open.
            self._unfocus()
            self.slide.run(0.0, self._closed, speed)

    def _closed(self):
        self.closing = False
        if self.get_visible():
            self.set_visible(False)
            self._pick_mode(None)
            self.shell.grid_changed()

    def toggle(self):
        if self.is_open() and not self.closing:
            self.close_grid()
        else:
            self.open_grid()

    def app_menu(self, tile):
        """An app held in the grid or the list."""
        if self.picking is not None:
            return
        app, here = tile.app, self.connector()
        extra = {}
        if not any(app.app_id in page for page in self.shell.home_layout.get(here, [])):
            extra["add-home"] = lambda: self._add_home(app)
        self.shell.open_app_menu(
            here,
            app.app_id,
            None,
            appmenu.anchor_of(tile.button),
            extra=extra,
            used=self.close_grid,
        )

    def _add_home(self, app):
        self.shell.add_to_home(app.app_id, self.connector())
        print(
            "duo-shell: %s added to the home screen of %s" % (app.app_id, self.connector()),
            flush=True,
        )

    def launch(self, app):
        if self.closing:
            return  # a second tap on a grid that is going
        if self.picking is not None:
            self.picking[1](app.app_id)
        else:
            self.shell.launch_on(self.connector(), app.info)
        self.close_grid()


def watch_apps(callback):
    """Call `callback` when the set of installed apps changes."""
    monitor = Gio.AppInfoMonitor.get()
    monitor.connect("changed", lambda _m: callback())
    return monitor
