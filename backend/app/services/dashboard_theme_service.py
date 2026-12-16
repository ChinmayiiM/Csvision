"""Controlled, library-agnostic dashboard theme validation and built-in presets."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ValidationError as PydanticValidationError

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.dashboard_customization import (
    DashboardThemeConfig,
    ThemeDisplayPreferences,
    ThemePresetLiteral,
    ThemeTokensConfig,
    assert_config_bounds,
)

_PRESET_LIGHT_TOKENS: dict[ThemePresetLiteral, dict[str, Any]] = {
    "minimal": {
        "tokens": {
            "background_color": "#FFFFFF",
            "surface_color": "#FFFFFF",
            "surface_elevated_color": "#F8FAFC",
            "text_primary_color": "#111827",
            "text_secondary_color": "#6B7280",
            "border_color": "#E5E7EB",
            "accent_color": "#2563EB",
            "font_family": "system_sans",
            "base_font_size": "md",
            "border_radius": "sm",
            "spacing_scale": "comfortable",
            "chart_palette": ["#2563EB", "#64748B", "#0EA5E9", "#10B981", "#F59E0B"],
        },
        "display_preferences": {
            "show_dashboard_title": True,
            "show_dashboard_description": False,
            "show_filter_bar": True,
            "show_last_updated": False,
            "show_widget_borders": False,
            "card_elevation": "flat",
        },
        "description": "Clean whitespace-first layout with subtle typography and flat cards.",
    },
    "professional": {
        "tokens": {
            "background_color": "#F8FAFC",
            "surface_color": "#FFFFFF",
            "surface_elevated_color": "#F1F5F9",
            "text_primary_color": "#0F172A",
            "text_secondary_color": "#475569",
            "border_color": "#E2E8F0",
            "accent_color": "#1D4ED8",
            "font_family": "inter",
            "base_font_size": "md",
            "border_radius": "md",
            "spacing_scale": "comfortable",
            "chart_palette": ["#1D4ED8", "#0284C7", "#059669", "#D97706", "#7C3AED", "#DB2777"],
        },
        "display_preferences": {
            "show_dashboard_title": True,
            "show_dashboard_description": True,
            "show_filter_bar": True,
            "show_last_updated": True,
            "show_widget_borders": True,
            "card_elevation": "subtle",
        },
        "description": (
            "Balanced executive dashboard styling with crisp cards and accessible contrast."
        ),
    },
    "compact": {
        "tokens": {
            "background_color": "#F1F5F9",
            "surface_color": "#FFFFFF",
            "surface_elevated_color": "#E2E8F0",
            "text_primary_color": "#0F172A",
            "text_secondary_color": "#475569",
            "border_color": "#CBD5E1",
            "accent_color": "#0F766E",
            "font_family": "inter",
            "base_font_size": "sm",
            "border_radius": "sm",
            "spacing_scale": "compact",
            "chart_palette": ["#0F766E", "#0284C7", "#6366F1", "#EA580C", "#65A30D"],
        },
        "display_preferences": {
            "show_dashboard_title": True,
            "show_dashboard_description": False,
            "show_filter_bar": True,
            "show_last_updated": True,
            "show_widget_borders": True,
            "card_elevation": "flat",
        },
        "description": "Information-dense spacing optimized for high widget counts.",
    },
    "analytical": {
        "tokens": {
            "background_color": "#F4F6F8",
            "surface_color": "#FFFFFF",
            "surface_elevated_color": "#EAEFF5",
            "text_primary_color": "#1E293B",
            "text_secondary_color": "#475569",
            "border_color": "#D0D7DE",
            "accent_color": "#4338CA",
            "font_family": "ibm_plex_sans",
            "base_font_size": "sm",
            "border_radius": "sm",
            "spacing_scale": "comfortable",
            "chart_palette": [
                "#4338CA",
                "#0891B2",
                "#15803D",
                "#CA8A04",
                "#B91C1C",
                "#9333EA",
                "#0369A1",
                "#C2410C",
            ],
        },
        "display_preferences": {
            "show_dashboard_title": True,
            "show_dashboard_description": True,
            "show_filter_bar": True,
            "show_last_updated": True,
            "show_widget_borders": True,
            "card_elevation": "subtle",
        },
        "description": (
            "High-differentiation 8-color chart palette suited for statistical exploration."
        ),
    },
}

_DARK_SURFACE_OVERRIDES: dict[ThemePresetLiteral, dict[str, str]] = {
    "minimal": {
        "background_color": "#09090B",
        "surface_color": "#111115",
        "surface_elevated_color": "#1C1C22",
        "text_primary_color": "#F4F4F5",
        "text_secondary_color": "#A1A1AA",
        "border_color": "#27272A",
    },
    "professional": {
        "background_color": "#0F172A",
        "surface_color": "#1E293B",
        "surface_elevated_color": "#334155",
        "text_primary_color": "#F8FAFC",
        "text_secondary_color": "#CBD5E1",
        "border_color": "#334155",
    },
    "compact": {
        "background_color": "#0C141A",
        "surface_color": "#16222B",
        "surface_elevated_color": "#22323E",
        "text_primary_color": "#F1F5F9",
        "text_secondary_color": "#94A3B8",
        "border_color": "#283946",
    },
    "analytical": {
        "background_color": "#0D1117",
        "surface_color": "#161B22",
        "surface_elevated_color": "#21262D",
        "text_primary_color": "#F0F6FC",
        "text_secondary_color": "#8B949E",
        "border_color": "#30363D",
    },
}


def build_theme_from_preset(
    preset: ThemePresetLiteral,
    *,
    mode: Literal["light", "dark", "system"] = "light",
) -> dict[str, Any]:
    """Generate a deterministic, validated theme_config object from a built-in preset."""
    spec = _PRESET_LIGHT_TOKENS[preset]
    tokens = dict(spec["tokens"])
    if mode == "dark":
        tokens.update(_DARK_SURFACE_OVERRIDES[preset])
    cfg = DashboardThemeConfig(
        schema_version=2,
        preset=preset,
        mode=mode,
        tokens=ThemeTokensConfig.model_validate(tokens),
        display_preferences=ThemeDisplayPreferences.model_validate(spec["display_preferences"]),
    )
    return cfg.model_dump(mode="json")


def list_theme_presets() -> list[dict[str, Any]]:
    """Return catalog metadata for all built-in presentation presets."""
    presets: list[dict[str, Any]] = []
    for key in ("minimal", "professional", "compact", "analytical"):
        preset_key: ThemePresetLiteral = key  # type: ignore[assignment]
        light_cfg = build_theme_from_preset(preset_key, mode="light")
        dark_cfg = build_theme_from_preset(preset_key, mode="dark")
        presets.append(
            {
                "id": preset_key,
                "name": preset_key.title(),
                "description": _PRESET_LIGHT_TOKENS[preset_key]["description"],
                "modes_supported": ["light", "dark", "system"],
                "light_preview": light_cfg,
                "dark_preview": dark_cfg,
            }
        )
    return presets


def validate_and_normalize_theme(
    raw_theme: DashboardThemeConfig | dict[str, Any] | None,
    settings: Settings,
) -> dict[str, Any]:
    """Validate bounds, tokens, hex colors, and HTML/CSS safety for dashboard themes."""
    if raw_theme is None:
        return build_theme_from_preset("minimal", mode="light")

    raw_dict = (
        raw_theme.model_dump(mode="json")
        if isinstance(raw_theme, DashboardThemeConfig)
        else raw_theme
    )
    if not isinstance(raw_dict, dict):
        raise ValidationError(
            "theme_config must be a JSON object.",
            details={"code": "INVALID_THEME_CONFIGURATION"},
        )

    assert_config_bounds(
        raw_dict,
        max_depth=settings.DASHBOARD_MAX_CONFIG_DEPTH,
        max_bytes=settings.DASHBOARD_MAX_CONFIG_BYTES,
        error_code="INVALID_THEME_CONFIGURATION",
        context="Dashboard theme_config",
    )

    try:
        parsed = DashboardThemeConfig.model_validate(raw_dict)
    except PydanticValidationError as exc:
        first = exc.errors()[0]
        raise ValidationError(
            f"Invalid dashboard theme configuration: {first['msg']}",
            details={
                "code": "INVALID_THEME_CONFIGURATION",
                "errors": [
                    {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", ""))}
                    for e in exc.errors()
                ],
            },
        ) from exc

    return parsed.model_dump(mode="json")
