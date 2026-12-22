"""Preserve RGBA through GLES, its EGL targets and the Symbian bitmap bridge.

Only the isolated ARM build is patched. RGB windows still use host GL.
"""
from pathlib import Path


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Unexpected SyGL source near {old.splitlines()[0]!r}.')
    return source.replace(old, new)


def _header(s):
    return _once(s, 'u32* color;', '''u32* color;
    int hasAlpha;
    unsigned colorMask;
    int pixmapDirty;''')


def _egl(s):
    # The current HW protocol forces an opaque clear and reads back RGB.
    # Honor the EGL config for offscreen surfaces without changing windows.
    s = _once(s, 's->kind = aKind;', '''s->kind = aKind;
    s->hasAlpha = c->a != 0;
    s->colorMask = 0xffffffffu;''')
    s = _once(s, 'sy_hw_surface_new(t, s);\t\t/* pbuffers;', 'if (!s->hasAlpha) sy_hw_surface_new(t, s);\t\t/* pbuffers;')
    s = _once(s, 'static void pixmap_flush(SySurface* s)', '''static void pixmap_reload(SySurface* s)
    {
    if (s && s->kind == 3 && !s->pixmapDirty && s->pixmap && s->color)
        sy_bitmap_copy(s->pixmap, s->color, s->w, s->h, 0);
    }

static void pixmap_flush(SySurface* s)''')
    s = _once(s, 'if (s && s->kind == 3 && s->pixmap && s->color)',
              'if (s && s->kind == 3 && s->pixmapDirty && s->pixmap && s->color)')
    s = _once(s, 'sy_bitmap_copy(s->pixmap, s->color, s->w, s->h, 1);',
              'if (!sy_bitmap_copy(s->pixmap, s->color, s->w, s->h, 1)) s->pixmapDirty = 0;')
    s = _once(s, 't->ctx = c; t->draw = dr; t->read = rd;', '''if (dr != t->draw) pixmap_reload(dr);
    if (rd != dr && rd != t->read) pixmap_reload(rd);
    t->ctx = c; t->draw = dr; t->read = rd;''')
    s = _once(s, 'sy_eglWaitNative(EGLint aEngine) { (void)aEngine; return EGL_TRUE; }', '''sy_eglWaitNative(EGLint aEngine)
    {
    (void)aEngine;
    SyThread* t = sy_thread_peek();
    if (t) {
        pixmap_reload(t->draw);
        if (t->read != t->draw) pixmap_reload(t->read);
    }
    return EGL_TRUE;
    }''')
    return s


def _bitmap(s):
    # MA is straight ARGB. MU has an unused high byte. For non-alpha
    # targets synthesize opaque A only when copying into the MA bitmap.
    s = _once(s, 'case EColor16MU:\n\t\tcase EColor16MA:', '''case EColor16MA:
            for (int x = 0; x < w; ++x)
                {
                u32* q = (u32*)row + x;
                if (aToBitmap) *q = aToBitmap == 2 ? p[x] : (p[x] | 0xff000000u);
                else p[x] = *q;
                }
            break;
        case EColor16MU:''')
    return s


def _gl(s):
    s = _once(s, 'static u32 pack_rgb(const float* c)', '''static void color_write(SyContext* c)
    {
    unsigned m = c->colorMask;
    c->draw->colorMask = ((m & 1) ? 0x00ff0000u : 0u) | ((m & 2) ? 0x0000ff00u : 0u)
                       | ((m & 4) ? 0x000000ffu : 0u) | ((m & 8) ? 0xff000000u : 0u);
    if (m && c->draw->kind == 3) c->draw->pixmapDirty = 1;
    }

static u32 pack_rgb(const float* c)''')
    s = _once(s, 'sy_raster_clear(c->draw, (mask & GL_COLOR_BUFFER_BIT) && c->colorMask, pack_rgb(c->clear),',
              '''u32 clear = pack_rgb(c->clear);
    if (c->draw->hasAlpha) {
        float a = c->clear[3];
        clear |= (a <= 0 ? 0u : a >= 1 ? 255u : (u32)(a * 255.0f + 0.5f)) << 24;
    }
    if (mask & GL_COLOR_BUFFER_BIT) color_write(c);
    sy_raster_clear(c->draw, (mask & GL_COLOR_BUFFER_BIT) && c->colorMask, clear,''')
    s = _once(s, 'st->writeColor = c->colorMask != 0;', 'color_write(c);\n\tst->writeColor = c->colorMask != 0;')
    s = _once(s, 'static int get_const(GLenum name, GLint* v)', '''static int draw_alpha(void)
    {
    SyContext* c = sy_cur();
    return c && c->draw && c->draw->hasAlpha;
    }

static int get_const(GLenum name, GLint* v)''')
    s = _once(s, 'case GL_ALPHA_BITS: case GL_STENCIL_BITS:',
              'case GL_ALPHA_BITS: *v = draw_alpha() ? 8 : 0; return 1;\n\tcase GL_STENCIL_BITS:')
    s = _once(s, 'GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES: *v = GL_RGB;',
              'GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES: *v = draw_alpha() ? GL_RGBA : GL_RGB;')
    s = _once(s, 'GL_IMPLEMENTATION_COLOR_READ_TYPE_OES: *v = GL_UNSIGNED_SHORT_5_6_5;',
              'GL_IMPLEMENTATION_COLOR_READ_TYPE_OES: *v = draw_alpha() ? GL_UNSIGNED_BYTE : GL_UNSIGNED_SHORT_5_6_5;')
    s = _once(s, 'sy_hw_sync(c->draw);', 'SySurface* s = sy_read_target(c);\n\tsy_hw_sync(s);')
    s = _once(s, 'SySurface* s = c->draw;', '')
    return _once(s, 'if (bpp == 4) d[3] = 255;', 'if (bpp == 4) d[3] = s->hasAlpha ? (u8)(px >> 24) : 255;')


def _texture(s):
    s = _once(s, 'd[i] = px | 0xff000000u;\t/* our colour buffers have no alpha: opaque */',
              '''int alpha = t->base == GL_RGBA || t->base == GL_ALPHA || t->base == GL_LUMINANCE_ALPHA;
            d[i] = s->hasAlpha && alpha ? px : (px | 0xff000000u);''')
    if s.count('copy_from_surface(t, c->draw,') != 2:
        raise ValueError('Unexpected texture read targets.')
    return s.replace('copy_from_surface(t, c->draw,', 'copy_from_surface(t, sy_read_target(c),')


def _read(s):
    return _once(s, '} SyContext;', '''} SyContext;

static inline SySurface* sy_read_target(SyContext* c)
    {
    SyThread* t = sy_thread_peek();
    return t && t->read ? t->read : c->draw;
    }''')


def apply(source):
    source = Path(source)
    for name, edit in (('sygl_int.h', _header), ('gl_int.h', _read), ('gl.c', _gl),
                       ('tex.c', _texture), ('egl.c', _egl), ('plat.cpp', _bitmap)):
        path = source / name
        text = edit(path.read_text(encoding='utf-8'))
        if name == 'egl.c':
            text = _once(text, 's->color, s->w, s->h, 1)) s->pixmapDirty',
                         's->color, s->w, s->h, s->hasAlpha ? 2 : 1)) s->pixmapDirty')
            text = _once(text, 'sy_bitmap_copy(aPixmap, s->color, s->w, s->h, 1)',
                         'sy_bitmap_copy(aPixmap, s->color, s->w, s->h, s->hasAlpha ? 2 : 1)')
        path.write_text(text, encoding='utf-8')
