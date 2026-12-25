"""Preserve RGBA through GLES, its EGL targets and the Symbian bitmap bridge.

Only the isolated ARM build is patched. RGB windows still use host GL.
"""

from pathlib import Path


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Unexpected SyGL source near {old.splitlines()[0]!r}.")
    return source.replace(old, new)


def _header(source):
    return _once(
        source,
        "u32* color;",
        """u32* color;
    int hasAlpha;
    unsigned colorMask;
    int pixmapDirty;""",
    )


def _egl(source):
    # The current HW protocol forces an opaque clear and reads back RGB.
    # Honor the EGL config for offscreen surfaces without changing windows.
    source = _once(
        source,
        "s->kind = aKind;",
        """s->kind = aKind;
    s->hasAlpha = c->a != 0;
    s->colorMask = 0xffffffffu;""",
    )
    source = _once(
        source,
        "sy_hw_surface_new(t, s);\t\t/* pbuffers;",
        """if (!s->hasAlpha) {
        sy_hw_surface_new(t, s);
    }   /* pbuffers;""",
    )
    source = _once(
        source,
        "static void pixmap_flush(SySurface* s)",
        """static int bitmapCopyMode(const SySurface* surface)
{
    if (surface->hasAlpha) {
        return 2;
    }
    return 1;
}

static void pixmap_reload(SySurface* surface)
{
    if (surface && surface->kind == 3 && !surface->pixmapDirty && surface->pixmap &&
        surface->color) {
        sy_bitmap_copy(surface->pixmap, surface->color, surface->w, surface->h, 0);
    }
}

static void pixmap_flush(SySurface* s)""",
    )
    source = _once(
        source,
        "if (s && s->kind == 3 && s->pixmap && s->color)",
        "if (s && s->kind == 3 && s->pixmapDirty && s->pixmap && s->color)",
    )
    source = _once(
        source,
        "sy_bitmap_copy(s->pixmap, s->color, s->w, s->h, 1);",
        """if (!sy_bitmap_copy(s->pixmap, s->color, s->w, s->h, bitmapCopyMode(s))) {
            s->pixmapDirty = 0;
        }""",
    )
    source = _once(
        source,
        "t->ctx = c; t->draw = dr; t->read = rd;",
        """if (dr != t->draw) {
        pixmap_reload(dr);
    }
    if (rd != dr && rd != t->read) {
        pixmap_reload(rd);
    }
    t->ctx = c;
    t->draw = dr;
    t->read = rd;""",
    )
    source = _once(
        source,
        "sy_eglWaitNative(EGLint aEngine) { (void)aEngine; return EGL_TRUE; }",
        """sy_eglWaitNative(EGLint aEngine)
{
    (void)aEngine;
    SyThread* thread = sy_thread_peek();
    if (thread) {
        pixmap_reload(thread->draw);
        if (thread->read != thread->draw) {
            pixmap_reload(thread->read);
        }
    }
    return EGL_TRUE;
}""",
    )
    return source


def _bitmap(source):
    # MA is straight ARGB. MU has an unused high byte. For non-alpha
    # targets synthesize opaque A only when copying into the MA bitmap.
    source = _once(
        source,
        "case EColor16MU:\n\t\tcase EColor16MA:",
        """case EColor16MA:
            for (int column = 0; column < w; column = column + 1) {
                u32* bitmapPixel = (u32*)row + column;
                if (aToBitmap == 2) {
                    *bitmapPixel = p[column];
                } else if (aToBitmap) {
                    *bitmapPixel = p[column] | 0xff000000u;
                } else {
                    p[column] = *bitmapPixel;
                }
            }
            break;
        case EColor16MU:""",
    )
    return source


def _openGl(source):
    source = _once(
        source,
        "static u32 pack_rgb(const float* c)",
        """static void color_write(SyContext* context)
{
    unsigned channelMask = context->colorMask;
    u32 pixelMask = 0;
    if (channelMask & 1) {
        pixelMask = pixelMask | 0x00ff0000u;
    }
    if (channelMask & 2) {
        pixelMask = pixelMask | 0x0000ff00u;
    }
    if (channelMask & 4) {
        pixelMask = pixelMask | 0x000000ffu;
    }
    if (channelMask & 8) {
        pixelMask = pixelMask | 0xff000000u;
    }
    context->draw->colorMask = pixelMask;
    if (channelMask && context->draw->kind == 3) {
        context->draw->pixmapDirty = 1;
    }
}

static u32 pack_rgb(const float* c)""",
    )
    source = _once(
        source,
        "sy_raster_clear(c->draw, (mask & GL_COLOR_BUFFER_BIT) && c->colorMask, pack_rgb(c->clear),",
        """u32 clear = pack_rgb(c->clear);
    if (c->draw->hasAlpha) {
        float alpha = c->clear[3];
        u32 alphaByte;
        if (alpha <= 0) {
            alphaByte = 0;
        } else if (alpha >= 1) {
            alphaByte = 255;
        } else {
            alphaByte = (u32)(alpha * 255.0f + 0.5f);
        }
        clear = clear | (alphaByte << 24);
    }
    if (mask & GL_COLOR_BUFFER_BIT) {
        color_write(c);
    }
    sy_raster_clear(c->draw, (mask & GL_COLOR_BUFFER_BIT) && c->colorMask, clear,""",
    )
    source = _once(
        source,
        "st->writeColor = c->colorMask != 0;",
        "color_write(c);\n\tst->writeColor = c->colorMask != 0;",
    )
    source = _once(
        source,
        "static int get_const(GLenum name, GLint* v)",
        """static int draw_alpha(void)
{
    SyContext* context = sy_cur();
    return context && context->draw && context->draw->hasAlpha;
}

static int get_const(GLenum name, GLint* v)""",
    )
    source = _once(
        source,
        "case GL_ALPHA_BITS: case GL_STENCIL_BITS:",
        """case GL_ALPHA_BITS:
        if (draw_alpha()) {
            *v = 8;
        } else {
            *v = 0;
        }
        return 1;
    case GL_STENCIL_BITS:""",
    )
    source = _once(
        source,
        "GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES: *v = GL_RGB;",
        """GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES:
        if (draw_alpha()) {
            *v = GL_RGBA;
        } else {
            *v = GL_RGB;
        }
       """,
    )
    source = _once(
        source,
        "GL_IMPLEMENTATION_COLOR_READ_TYPE_OES: *v = GL_UNSIGNED_SHORT_5_6_5;",
        """GL_IMPLEMENTATION_COLOR_READ_TYPE_OES:
        if (draw_alpha()) {
            *v = GL_UNSIGNED_BYTE;
        } else {
            *v = GL_UNSIGNED_SHORT_5_6_5;
        }
       """,
    )
    source = _once(
        source, "sy_hw_sync(c->draw);", "SySurface* s = sy_read_target(c);\n\tsy_hw_sync(s);"
    )
    source = _once(source, "SySurface* s = c->draw;", "")
    return _once(
        source,
        "if (bpp == 4) d[3] = 255;",
        """if (bpp == 4) {
                    if (s->hasAlpha) {
                        d[3] = (u8)(px >> 24);
                    } else {
                        d[3] = 255;
                    }
                }""",
    )


def _texture(source):
    source = _once(
        source,
        "d[i] = px | 0xff000000u;\t/* our colour buffers have no alpha: opaque */",
        """int alpha = t->base == GL_RGBA || t->base == GL_ALPHA || t->base == GL_LUMINANCE_ALPHA;
            if (s->hasAlpha && alpha) {
                d[i] = px;
            } else {
                d[i] = px | 0xff000000u;
            }""",
    )
    if source.count("copy_from_surface(t, c->draw,") != 2:
        raise ValueError("Unexpected texture read targets.")
    return source.replace(
        "copy_from_surface(t, c->draw,", "copy_from_surface(t, sy_read_target(c),"
    )


def _read(source):
    return _once(
        source,
        "} SyContext;",
        """} SyContext;

static inline SySurface* sy_read_target(SyContext* context)
{
    SyThread* thread = sy_thread_peek();
    if (thread && thread->read) {
        return thread->read;
    }
    return context->draw;
}""",
    )


def apply(source):
    source = Path(source)
    for name, edit in (
        ("sygl_int.h", _header),
        ("gl_int.h", _read),
        ("gl.c", _openGl),
        ("tex.c", _texture),
        ("egl.c", _egl),
        ("plat.cpp", _bitmap),
    ):
        path = source / name
        text = edit(path.read_text(encoding="utf-8"))
        if name == "egl.c":
            text = _once(
                text,
                "if (!aPixmap || sy_bitmap_copy(aPixmap, s->color, s->w, s->h, 1)) return fail(t, EGL_BAD_NATIVE_PIXMAP);",
                """if (!aPixmap || sy_bitmap_copy(aPixmap, s->color, s->w, s->h, bitmapCopyMode(s))) {
        return fail(t, EGL_BAD_NATIVE_PIXMAP);
    }""",
            )
        path.write_text(text, encoding="utf-8")
