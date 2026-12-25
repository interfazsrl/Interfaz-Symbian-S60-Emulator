"""Preserve RGBA in the staged SyGL software rasterizer for menu surfaces."""

from pathlib import Path


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Unexpected SyGL rasterizer near {old.splitlines()[0]!r}.")
    return source.replace(old, new)


def _raster(source):
    # The existing signed pixel doubles as a discard sentinel. With an alpha
    # channel even opaque white is 0xffffffff. Keep the two results separate.
    source = _once(
        source,
        "/* the general fragment path: returns the 0x00RRGGBB to write, or -1 to discard (alpha test) */",
        "/* Return zero to discard both color and depth. Every u32 is a valid RGBA pixel. */",
    )
    source = _once(source, "u32 aDst, int aFog)", "u32 aDst, int aFog, int hasAlpha, u32* out)")
    source = _once(
        source,
        "return -1;\n\tif (st->blend)",
        "{\n            return 0;\n        }\n    if (st->blend)",
    )
    source = _once(
        source,
        "db = aDst & 0xff, da = 255;",
        """db = aDst & 0xff, da = 255;
        if (hasAlpha) {
            da = (int)(aDst >> 24);
        }""",
    )
    # Calculate alpha after the RGB factors have consumed the original source
    # alpha. GL_SRC_ALPHA_SATURATE has a distinct alpha-channel factor.
    source = _once(
        source,
        "return (r << 16) | (g << 8) | b;",
        """u32 pixel = ((u32)r << 16) | ((u32)g << 8) | (u32)b;
    if (hasAlpha) {
        pixel = pixel | ((u32)a << 24);
    }
    *out = pixel;
    return 1;""",
    )
    source = _once(
        source,
        "b = imin(m255(b, fb) + m255(db, gb), 255);",
        """b = imin(m255(b, fb) + m255(db, gb), 255);
        if (hasAlpha) {
            int sourceAlphaFactor = blend_factor(st->blendSrc, a, a, da, da, 1);
            int destinationAlphaFactor = blend_factor(st->blendDst, a, a, da, da, 1);
            a = imin(m255(a, sourceAlphaFactor) + m255(da, destinationAlphaFactor), 255);
        }""",
    )

    # The original untextured RGB loop never interpolates alpha. Leave it
    # intact for RGB targets, including their implicit opaque destination.
    source = _once(
        source,
        "int general = aSt->tex ||",
        """const int hasAlpha = aS->hasAlpha;
    u32 mask = 0xffffffffu;
    if (hasAlpha) {
        mask = aS->colorMask;
    }
    int general = hasAlpha || aSt->tex ||""",
    )
    source = _once(
        source,
        "int c = shade(aSt,",
        """u32 shadedPixel;
                    if (shade(aSt,""",
    )
    source = _once(
        source,
        "row[x], cf >> 16);\n\t\t\t\t\tif (c >= 0)",
        "row[x], cf >> 16, hasAlpha, &shadedPixel))",
    )
    source = _once(
        source,
        "row[x] = (u32)c;",
        """{
                                row[x] = (shadedPixel & mask) | (row[x] & ~mask);
                            }""",
    )

    # Color clears honor the channel mask too, including transparent clears.
    # Preserve the fast fill for unmasked RGBA and all existing RGB clears.
    source = _once(
        source,
        "for (int x = x0; x < x1; ++x) p[x] = aRgb;",
        """if (!aS->hasAlpha || aS->colorMask == 0xffffffffu) {
                for (int column = x0; column < x1; column = column + 1) {
                    p[column] = aRgb;
                }
            } else {
                u32 mask = aS->colorMask;
                for (int column = x0; column < x1; column = column + 1) {
                    p[column] = (aRgb & mask) | (p[column] & ~mask);
                }
            }""",
    )
    return source


def apply(source):
    """Update raster.c in the private SyGL build directory."""
    path = Path(source) / "raster.c"
    updated = _raster(path.read_text(encoding="utf-8"))
    path.write_text(updated, encoding="utf-8")
