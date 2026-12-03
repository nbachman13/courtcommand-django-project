"""Division colors: a soft Apple-style tint plus a small dot. Full class strings so Tailwind sees them."""
COLORS = {
    name: {
        "chip": f"bg-{name}-50 text-slate-900 dark:bg-{name}-500/15 dark:text-white",
        "dot": f"bg-{name}-500",
        "bar": f"border-l-{name}-500",
    }
    for name in ["blue", "teal", "indigo", "orange", "pink", "green", "purple", "amber", "cyan", "rose", "emerald", "sky", "violet", "fuchsia", "lime"]
}
COLOR_KEYS = ["blue", "teal", "indigo", "orange", "pink", "green", "purple", "amber", "cyan", "rose"]


def color_for(key: str) -> dict[str, str]:
    return COLORS.get(key, COLORS["blue"])
