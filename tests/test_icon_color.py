"""Regression test for the GLES state sequence used by animated menu icons."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from guest import build_icons, icon_color, icon_pixmap, icon_raster

SYGL = Path(__file__).resolve().parents[1] / "vendor/qembian/src/sygl"


# Exercise the real SyGL state, transform and raster code on a tiny surface.
# No SDK, Nokia firmware, live emulator or graphics driver required.
PROGRAM = r"""
#include <stdlib.h>
#include <math.h>
#define __builtin_return_address(n) 0
#define SYGL_SCREEN_SHORT 240
#define SYGL_SCREEN_LONG 320
#define SYGL_EGL_VENDOR "test"
#define SYGL_EGL_VERSION "1.1"
#include "gl.c"
#include "tex.c"
#include "egl.c"
static SyThread thread;
SyThread* sy_thread(void) { return &thread; }
SyThread* sy_thread_peek(void) { return &thread; }
void* sy_alloc(int n) { return malloc(n); }
void* sy_allocz(int n) { return calloc(1, n); }
void* sy_big_alloc(int n) { return malloc(n); }
void sy_free(void* p) { free(p); }
void sy_big_free(void* p) { free(p); }
void sy_hw_tex_free(void* p) {}
void sy_hw_sync(SySurface* s) {}
const char* const sygl_names[] = {"test"};
void sy_hw_surface_new(SyThread* t, SySurface* s) { if (s->hasAlpha) abort(); }
void sy_hw_surface_free(SyThread* t, SySurface* s) {}
void sy_hw_terminate(SyThread* t) {}
void sy_dsa_destroy(SySurface* s) {}
unsigned sy_ms(void) { abort(); }
int sy_window_rect(void* win, int* x, int* y, int* w, int* h) { abort(); }
int sy_display_open(SyThread* t) { abort(); }
int sy_display_rotation(SyThread* t) { abort(); }
void sy_display_wait_vsync(SyThread* t) { abort(); }
int sy_display_ctl(SyThread* t, int fn, void* arg) { abort(); }
int sy_fb_info(SyThread* t) { abort(); }
int sy_dsa_region(SyThread* t, SySurface* s, int* rects, int max) { abort(); }

/* A native 16x16 ARGB bitmap. Mode 2 is the alpha-preserving copy. */
int sy_bitmap_info(void* bitmap, int* w, int* h, int* mode) {
    *w = *h = 16; *mode = 12; return 0;
}
int sy_bitmap_copy(void* bitmap, u32* pixels, int w, int h, int direction) {
    if (w != 16 || h != 16) abort();
    if (direction == 2) memcpy(bitmap, pixels, 256 * sizeof(u32));
    else if (!direction) memcpy(pixels, bitmap, 256 * sizeof(u32));
    else abort();
    return 0;
}
float sy_powf(float x, float y) { return powf(x,y); }
float sy_sinf(float x) { return sinf(x); }
float sy_cosf(float x) { return cosf(x); }
float sy_sqrtf(float x) { return sqrtf(x); }
void sy_hw_clear(SySurface* s, int a, u32 b, int c, u16 d, int e, int f, int g, int h) { abort(); }
void sy_hw_triangle(SySurface* s, const SyRState* r, const SyRVtx* a, const SyRVtx* b, const SyRVtx* c) { abort(); }

static int selectors(void) {
    u32 colors[256] = {0};
    SySurface surface = {0};
    surface.w = surface.h = 16;
    surface.color = colors;
    thread.ctx = sy_gl_create(0);
    sy_gl_made_current(thread.ctx, &surface);
    float vertices[] = {-1,-1, 1,-1, -1,1, 1,1};
    float coords[] = {0,0, 1,0, 0,1, 1,1};
    unsigned char pixels[] = {252,24,0,255, 0,24,252,255};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(2, GL_FLOAT, 0, vertices);
    sy_glEnable(GL_TEXTURE_2D);
    sy_glBindTexture(GL_TEXTURE_2D, 9);
    sy_glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 2, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    sy_glEnableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, coords);
    sy_glActiveTexture(GL_TEXTURE0+1);
    sy_glDisable(GL_TEXTURE_2D);
    sy_glBindTexture(GL_TEXTURE_2D, 0);
    if (!sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY)) return 1;
    sy_glClientActiveTexture(GL_TEXTURE0+1);
    sy_glDisableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, NULL);
    sy_glMatrixMode(GL_TEXTURE);
    sy_glTranslatef(0.5f, 0, 0);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    for (int i=0; i<256; ++i) {
        u32 want = (i%16 < 8) ? 0xfc1800 : 0x0018fc;
        if ((colors[i] & 0xffffff) != want) return 2;
    }
    sy_glActiveTexture(GL_TEXTURE0);
    if (!sy_glIsEnabled(GL_TEXTURE_2D) || sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY)) return 3;
    sy_glClientActiveTexture(GL_TEXTURE0);
    if (!sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY)) return 4;
    int name = 0;
    sy_glGetIntegerv(GL_TEXTURE_BINDING_2D, &name);
    if (name != 9 || sy_glGetError() != GL_NO_ERROR) return 5;
    sy_gl_destroy(thread.ctx);
    thread.ctx = NULL;
    return 0;
}

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return 1; } } while (0)

static void triangle(float z) {
    float vertices[] = {-1,-1,z, 1,-1,z, 0,1,z};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(3, GL_FLOAT, 0, vertices);
    sy_glDrawArrays(GL_TRIANGLES, 0, 3);
}

static int rgba(SySurface* s) {
    int bits = 0, format = 0, type = 0;
    sy_glGetIntegerv(GL_ALPHA_BITS, &bits);
    sy_glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES, &format);
    sy_glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_TYPE_OES, &type);
    CHECK(bits == 8 && format == GL_RGBA && type == GL_UNSIGNED_BYTE);
    sy_glClearColor(1, 0, 0, 0);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(s->color[0] == 0x00ff0000u);
    sy_glColorMask(0, 1, 0, 1);
    sy_glClearColor(0, 1, 1, 0.5f);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(s->color[0] == 0x80ffff00u);
    sy_glColorMask(1, 0, 1, 0);
    sy_glColor4f(0, 0, 1, 1);
    triangle(0);
    CHECK(s->color[8*16+8] == 0x8000ffffu);
    CHECK(s->color[0] == 0x80ffff00u);
    return 0;
}

static int texture(SySurface* s) {
    const u8 pixels[] = {255,255,255,0, 128,0,0,128};
    float vertices[] = {-1,-1, 1,-1, -1,1, 1,1};
    float coords[] = {0,0, 1,0, 0,1, 1,1};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(2, GL_FLOAT, 0, vertices);
    sy_glEnableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, coords);
    sy_glEnable(GL_TEXTURE_2D);
    sy_glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 2, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    u8 result[8];
    sy_glReadPixels(7, 0, 2, 1, GL_RGBA, GL_UNSIGNED_BYTE, result);
    CHECK(!memcmp(pixels, result, sizeof(result)));

    /* A half-transparent premultiplied red over quarter-transparent blue. */
    sy_glClearColor(0, 0, 64.0f/255, 64.0f/255);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    sy_glEnable(GL_BLEND);
    sy_glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    CHECK(s->color[8] == 0xa0800020u);
    return 0;
}

static int depth(SySurface* s) {
    int center = 8*16+8;
    CHECK(s->depth);
    sy_glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    sy_glEnable(GL_DEPTH_TEST);
    sy_glEnable(GL_ALPHA_TEST);
    sy_glAlphaFunc(0x0204 /* GL_GREATER */, 0.5f);
    sy_glColor4f(1, 0, 0, 0.25f);
    triangle(-0.9f);
    CHECK(s->color[center] == 0 && s->depth[center] == 65535);
    /* White used to collide with the signed discard sentinel. */
    sy_glColor4f(1, 1, 1, 1);
    triangle(-0.5f);
    u16 nearDepth = s->depth[center];
    CHECK(s->color[center] == 0xffffffffu && nearDepth > 16000 && nearDepth < 17000);
    sy_glColor4f(0, 1, 0, 1);
    triangle(0.5f);
    CHECK(s->color[center] == 0xffffffffu && s->depth[center] == nearDepth);
    sy_glClear(GL_DEPTH_BUFFER_BIT);
    triangle(0.5f);
    CHECK(s->color[center] == 0xff00ff00u && s->depth[center] > 49000 && s->depth[center] < 50000);
    return 0;
}

static int pixmap(SySurface* draw) {
    u32 native[256] = {0};
    native[15*16] = 0x40112233u;
    SySurface* read = sy_eglCreatePixmapSurface(SY_DISPLAY, (EGLConfig)3, native, NULL);
    CHECK(read && sy_eglMakeCurrent(SY_DISPLAY, draw, read, thread.ctx));
    sy_glClearColor(1, 0, 0, 1);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    u8 pixel[4];
    sy_glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    CHECK(draw->color[0] == 0xffff0000u);
    CHECK(pixel[0] == 0x11 && pixel[1] == 0x22 && pixel[2] == 0x33 && pixel[3] == 0x40);
    sy_glCopyTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 0, 0, 1, 1, 0);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0x40112233u);
    native[15*16] = 0x80778899u;
    CHECK(sy_eglWaitNative(0));
    sy_glCopyTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 0, 0, 1, 1);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0x80778899u);
    sy_glCopyTexImage2D(GL_TEXTURE_2D, 0, GL_RGB, 0, 0, 1, 1, 0);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0xff778899u);

    CHECK(sy_eglMakeCurrent(SY_DISPLAY, read, read, thread.ctx));
    sy_glClearColor(0, 1, 0, 0.5f);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(sy_eglWaitNative(0));
    CHECK(sy_eglWaitGL());
    CHECK(native[0] == 0x8000ff00u);
    /* A clean cached surface must not overwrite a newer native icon. */
    native[0] = 0x20445566u;
    CHECK(sy_eglDestroySurface(SY_DISPLAY, read));
    CHECK(native[0] == 0x20445566u);
    return 0;
}

static int rgb(SySurface* s) {
    /* A non-alpha config still has an implicit opaque destination. */
    int bits = 8;
    u8 pixel[4];
    sy_glGetIntegerv(GL_ALPHA_BITS, &bits);
    CHECK(!s->hasAlpha && bits == 0);
    sy_glClearColor(0, 0, 1, 0);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    sy_glEnable(GL_BLEND);
    sy_glBlendFunc(GL_DST_ALPHA, GL_ZERO);
    sy_glColor4f(1, 0, 0, 0);
    triangle(0);
    sy_glReadPixels(8, 8, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    CHECK(pixel[0] == 255 && !pixel[1] && !pixel[2] && pixel[3] == 255);
    return 0;
}

int main(int argc, char** argv) {
    CHECK(argc == 2);
    if (!strcmp(argv[1], "selectors")) return selectors();
    const EGLint size[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
    CHECK(sy_eglInitialize(SY_DISPLAY, NULL, NULL));
    EGLConfig config = !strcmp(argv[1], "rgb") ? (EGLConfig)1 : (EGLConfig)3;
    EGLContext ctx = sy_eglCreateContext(SY_DISPLAY, config, NULL, NULL);
    SySurface* s = sy_eglCreatePbufferSurface(SY_DISPLAY, config, size);
    CHECK(ctx && s && sy_eglMakeCurrent(SY_DISPLAY, s, s, ctx));
    if (!strcmp(argv[1], "rgb")) CHECK(!rgb(s));
    else if (!strcmp(argv[1], "rgba")) CHECK(!rgba(s));
    else if (!strcmp(argv[1], "texture")) CHECK(!texture(s));
    else if (!strcmp(argv[1], "depth")) CHECK(!depth(s));
    else if (!strcmp(argv[1], "pixmap")) CHECK(!pixmap(s));
    else return 2;
    CHECK(sy_glGetError() == GL_NO_ERROR);
    CHECK(sy_eglDestroySurface(SY_DISPLAY, s));
    CHECK(sy_eglDestroyContext(SY_DISPLAY, ctx));
    return 0;
}
"""


def _compile(folder):
    if os.name == "nt":
        root = Path(os.environ["ProgramFiles(x86)"])
        compilers = sorted(
            (root / "Microsoft Visual Studio").glob(
                "*/BuildTools/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe"
            )
        )
        kits = root / "Windows Kits/10"
        if not compilers or not (kits / "Include").exists():
            raise unittest.SkipTest("Native C compiler not installed.")
        compiler = compilers[-1]
        tools = compiler.parents[3]
        sdk = sorted((kits / "Include").iterdir())[-1]
        libs = kits / "Lib" / sdk.name
        command = [
            compiler,
            "/nologo",
            "/std:c11",
            "/O2",
            "/DSYGL_HOST",
            "/w",
            "/I" + str(tools / "include"),
            "/I" + str(sdk / "ucrt"),
            "sample.c",
            "raster.c",
            "light.c",
            "/Fesample.exe",
            "/link",
            "/LIBPATH:" + str(tools / "lib/x64"),
            "/LIBPATH:" + str(libs / "ucrt/x64"),
            "/LIBPATH:" + str(libs / "um/x64"),
        ]
    elif shutil.which("cc"):
        command = [
            "cc",
            "-std=c11",
            "-O2",
            "-DSYGL_HOST",
            "sample.c",
            "raster.c",
            "light.c",
            "-lm",
            "-o",
            "sample.exe",
        ]
    else:
        raise unittest.SkipTest("Native C compiler not installed.")
    subprocess.run(command, cwd=folder, check=True, timeout=30)


class IconColorTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sygl"
        self.folder = folder
        shutil.copytree(SYGL, folder)
        for name in ("gl.c", "egl.c"):
            path = folder / name
            text = build_icons.fixFrameLogging(path.read_text(encoding="utf-8"))
            path.write_text(text, encoding="utf-8")

    def testIsolateSelectorsWithoutAdvertisingMultitexturing(self):
        icon_color.apply(self.folder)
        graphicsSource = (self.folder / "gl.c").read_text(encoding="utf-8")
        tex = (self.folder / "tex.c").read_text(encoding="utf-8")
        self.assertIn("GL_MAX_TEXTURE_UNITS: *v = 1;", graphicsSource)
        self.assertIn("c->unit[c->clientTexture].ta", graphicsSource)
        self.assertIn("c->unit[c->activeTexture].texture2D", tex)
        self.assertNotIn("only unit 0 so far", tex)
        self.assertNotIn("__builtin_return_address(1)", graphicsSource)

    def testStateAndPixels(self):
        icon_color.apply(self.folder)
        icon_pixmap.apply(self.folder)
        icon_raster.apply(self.folder)
        (self.folder / "identity.h").write_text(
            '#define SYGL_GL_VENDOR "test"\n'
            '#define SYGL_GL_RENDERER "test"\n'
            '#define SYGL_GL_VERSION "test"\n'
        )
        (self.folder / "n95imports.h").write_text("#define N95_RDebug_Printf printf\n")
        (self.folder / "sample.c").write_text(PROGRAM)
        _compile(self.folder)
        for case in ("selectors", "rgb", "rgba", "texture", "depth", "pixmap"):
            with self.subTest(case=case):
                result = subprocess.run(
                    [self.folder / "sample.exe", case],
                    cwd=self.folder,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
