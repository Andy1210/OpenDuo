"""Duo Settings in the user's palette (look.py): libadwaita's colours set
from the roles, and the grouped rows of the drawing."""

from . import look

# libadwaita's names for the roles. As named colours and as the variables
# libadwaita 1.6 and later reads.
ROLES = {
    "window_bg_color": "bg",
    "window_fg_color": "text",
    "view_bg_color": "bg",
    "view_fg_color": "text",
    "headerbar_bg_color": "bg",
    "headerbar_fg_color": "text",
    "headerbar_backdrop_color": "bg",
    "sidebar_bg_color": "bg",
    "sidebar_fg_color": "text",
    "sidebar_backdrop_color": "bg",
    "secondary_sidebar_bg_color": "bg",
    "secondary_sidebar_fg_color": "text",
    "card_bg_color": "card",
    "card_fg_color": "text",
    "dialog_bg_color": "card",
    "dialog_fg_color": "text",
    "popover_bg_color": "card_raised",
    "popover_fg_color": "text",
    "overview_bg_color": "bg",
    "overview_fg_color": "text",
    "accent_bg_color": "accent",
    "accent_fg_color": "on_accent",
    "accent_color": "accent",
    "destructive_bg_color": "danger",
    "destructive_fg_color": "on_danger",
    "destructive_color": "danger_text",
    "error_color": "danger_text",
}

RULES = """
.touch-layout row.activatable:hover:not(:active) { background-color: @sd_card; }
.touch-layout row.activatable:focus:not(:focus-visible) { background-color: @sd_card; }
headerbar { box-shadow: none; }
.dim-label, .dimmed, .subtitle, preferencesgroup .description, .property .title { opacity: 1; color: @sd_dim; }

/* Rows in groups: close together, round only at the group's ends. */
list.boxed-list, list.page-list { background: none; box-shadow: none; border: none; }
list.boxed-list > row, list.page-list > row {
  background-color: @sd_card; border: none; box-shadow: none;
  border-radius: 8px; margin-bottom: 3px; }
list.boxed-list > row:first-child { border-top-left-radius: 24px; border-top-right-radius: 24px; }
list.boxed-list > row:last-child { border-bottom-left-radius: 24px; border-bottom-right-radius: 24px; margin-bottom: 0; }
list.boxed-list > row.activatable:active, list.page-list > row:active { background-color: @sd_card_pressed; }
list.boxed-list > row label.title, list.page-list label.title { font-weight: 700; }
list.page-list { padding: 0 20px 20px 20px; }
list.page-list > row { min-height: 56px; }
list.page-list > row.first { border-top-left-radius: 24px; border-top-right-radius: 24px; }
list.page-list > row.last { border-bottom-left-radius: 24px; border-bottom-right-radius: 24px; margin-bottom: 12px; }
list.page-list > row:selected { background-color: @sd_card_pressed; color: @sd_text; }
list.page-list label.title { font-size: 15px; }
list.page-list label.subtitle { font-size: 12.5px; }
.settings-icon { -gtk-icon-size: 18px; min-width: 36px; min-height: 36px; border-radius: 18px;
  background-color: @sd_accent; color: @sd_on_accent; margin-right: 2px; }
.big-title { font-size: 32px; font-weight: 800; }
.page-search { min-height: 44px; border-radius: 22px; padding: 0 16px; margin: 4px 20px 12px 20px;
  background-color: @sd_card_raised; color: @sd_text; border: none; box-shadow: none; }

/* A choice shown as pictures (choices.py). */
button.choice { padding: 10px 2px 8px 2px; border-radius: 18px; background: none; border: 2px solid transparent;
  box-shadow: none; font-size: 12px; font-weight: 600; }
button.choice:checked { background-color: @sd_card_raised; border-color: @sd_accent; }

.wp-frame { border-radius: 14px; border: 2px solid transparent; }
.wp-default { background-image: linear-gradient(to bottom, @sd_card_raised, @sd_bg 70%); }
.wp-black { background-color: #000000; }
.wp-tile.selected .wp-frame { border-color: @sd_accent; }
.wp-tile { padding: 4px; }
.big-status { font-size: 1.6em; font-weight: 800; }
.code-label { font-size: 2.2em; font-weight: 800; letter-spacing: 4px; }
"""


def colours_css(palette, light=False):
    """Everything that changes with the palette or with dark and light."""
    roles = look.colours(palette, light)
    named = "".join("@define-color %s %s;\n" % (n, roles[r]) for n, r in ROLES.items())
    variables = "".join("  --%s: %s;\n" % (n.replace("_", "-"), roles[r]) for n, r in ROLES.items())
    return look.css(palette, light=light) + named + ":root {\n" + variables + "}\n"
