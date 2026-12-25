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
#define __builtin_return_address(stackLevel) 0
#define SYGL_SCREEN_SHORT 240
#define SYGL_SCREEN_LONG 320
#define SYGL_EGL_VENDOR "test"
#define SYGL_EGL_VERSION "1.1"
#include "gl.c"
#include "tex.c"
#include "egl.c"

static SyThread thread;

SyThread* sy_thread(void)
{
    return &thread;
}

SyThread* sy_thread_peek(void)
{
    return &thread;
}

void* sy_alloc(int byteCount)
{
    return malloc(byteCount);
}

void* sy_allocz(int byteCount)
{
    return calloc(1, byteCount);
}

void* sy_big_alloc(int byteCount)
{
    return malloc(byteCount);
}

void sy_free(void* memory)
{
    free(memory);
}

void sy_big_free(void* memory)
{
    free(memory);
}

void sy_hw_tex_free(void* memory)
{
}

void sy_hw_sync(SySurface* surface)
{
}

const char* const sygl_names[] = {"test"};

void sy_hw_surface_new(SyThread* currentThread, SySurface* surface)
{
    if (surface->hasAlpha)
    {
        abort();
    }
}

void sy_hw_surface_free(SyThread* currentThread, SySurface* surface)
{
}

void sy_hw_terminate(SyThread* currentThread)
{
}

void sy_dsa_destroy(SySurface* surface)
{
}

unsigned sy_ms(void)
{
    abort();
}

int sy_window_rect(void* window, int* left, int* top, int* width, int* height)
{
    abort();
}

int sy_display_open(SyThread* currentThread)
{
    abort();
}

int sy_display_rotation(SyThread* currentThread)
{
    abort();
}

void sy_display_wait_vsync(SyThread* currentThread)
{
    abort();
}

int sy_display_ctl(SyThread* currentThread, int operation, void* argument)
{
    abort();
}

int sy_fb_info(SyThread* currentThread)
{
    abort();
}

int sy_dsa_region(SyThread* currentThread, SySurface* surface, int* rectangles, int capacity)
{
    abort();
}

/* A native 16x16 ARGB bitmap. Mode 2 is the alpha-preserving copy. */

int sy_bitmap_info(void* bitmap, int* width, int* height, int* mode)
{
    *height = 16;
    *width = 16;
    *mode = 12;
    return 0;
}

int sy_bitmap_copy(void* bitmap, u32* pixels, int width, int height, int direction)
{
    if (width != 16 || height != 16)
    {
        abort();
    }
    if (direction == 2)
    {
        memcpy(bitmap, pixels, 256 * sizeof(u32));
    }
    else if (!direction)
    {
        memcpy(pixels, bitmap, 256 * sizeof(u32));
    }
    else
    {
        abort();
    }
    return 0;
}

float sy_powf(float base, float exponent)
{
    return powf(base, exponent);
}

float sy_sinf(float angle)
{
    return sinf(angle);
}

float sy_cosf(float angle)
{
    return cosf(angle);
}

float sy_sqrtf(float value)
{
    return sqrtf(value);
}

void sy_hw_clear(SySurface* surface, int clearColor, u32 color, int clearDepth, u16 depthValue,
                 int left, int top, int width, int height)
{
    abort();
}

void sy_hw_triangle(SySurface* surface, const SyRState* renderState, const SyRVtx* firstVertex,
                    const SyRVtx* secondVertex, const SyRVtx* thirdVertex)
{
    abort();
}

static int checkTextureSelectors(void)
{
    u32 colors[256] = {0};
    SySurface surface = {0};
    surface.h = 16;
    surface.w = 16;
    surface.color = colors;
    thread.ctx = sy_gl_create(0);
    sy_gl_made_current(thread.ctx, &surface);
    float vertices[] = {-1, -1, 1, -1, -1, 1, 1, 1};
    float textureCoordinates[] = {0, 0, 1, 0, 0, 1, 1, 1};
    unsigned char pixels[] = {252, 24, 0, 255, 0, 24, 252, 255};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(2, GL_FLOAT, 0, vertices);
    sy_glEnable(GL_TEXTURE_2D);
    sy_glBindTexture(GL_TEXTURE_2D, 9);
    sy_glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 2, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    sy_glEnableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, textureCoordinates);
    sy_glActiveTexture(GL_TEXTURE0 + 1);
    sy_glDisable(GL_TEXTURE_2D);
    sy_glBindTexture(GL_TEXTURE_2D, 0);
    if (!sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY))
    {
        return 1;
    }
    sy_glClientActiveTexture(GL_TEXTURE0 + 1);
    sy_glDisableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, NULL);
    sy_glMatrixMode(GL_TEXTURE);
    sy_glTranslatef(0.5f, 0, 0);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    for (int pixelIndex = 0; pixelIndex < 256; pixelIndex = pixelIndex + 1)
    {
        u32 expectedColor;
        if (pixelIndex % 16 < 8)
        {
            expectedColor = 0xfc1800;
        }
        else
        {
            expectedColor = 0x0018fc;
        }
        if ((colors[pixelIndex] & 0xffffff) != expectedColor)
        {
            return 2;
        }
    }
    sy_glActiveTexture(GL_TEXTURE0);
    if (!sy_glIsEnabled(GL_TEXTURE_2D) || sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY))
    {
        return 3;
    }
    sy_glClientActiveTexture(GL_TEXTURE0);
    if (!sy_glIsEnabled(GL_TEXTURE_COORD_ARRAY))
    {
        return 4;
    }
    int boundTexture = 0;
    sy_glGetIntegerv(GL_TEXTURE_BINDING_2D, &boundTexture);
    if (boundTexture != 9 || sy_glGetError() != GL_NO_ERROR)
    {
        return 5;
    }
    sy_gl_destroy(thread.ctx);
    thread.ctx = NULL;
    return 0;
}

#define CHECK(condition)                                                                           \
    do                                                                                             \
    {                                                                                              \
        if (!(condition))                                                                          \
        {                                                                                          \
            fprintf(stderr, "line %d: %s\n", __LINE__, #condition);                                \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)

static void drawTriangle(float depthCoordinate)
{
    float vertices[] = {-1, -1, depthCoordinate, 1, -1, depthCoordinate, 0, 1, depthCoordinate};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(3, GL_FLOAT, 0, vertices);
    sy_glDrawArrays(GL_TRIANGLES, 0, 3);
}

static int checkAlphaMask(SySurface* surface)
{
    int alphaBits = 0;
    int readFormat = 0;
    int readType = 0;
    sy_glGetIntegerv(GL_ALPHA_BITS, &alphaBits);
    sy_glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_FORMAT_OES, &readFormat);
    sy_glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_TYPE_OES, &readType);
    CHECK(alphaBits == 8 && readFormat == GL_RGBA && readType == GL_UNSIGNED_BYTE);
    sy_glClearColor(1, 0, 0, 0);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(surface->color[0] == 0x00ff0000u);
    sy_glColorMask(0, 1, 0, 1);
    sy_glClearColor(0, 1, 1, 0.5f);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(surface->color[0] == 0x80ffff00u);
    sy_glColorMask(1, 0, 1, 0);
    sy_glColor4f(0, 0, 1, 1);
    drawTriangle(0);
    CHECK(surface->color[8 * 16 + 8] == 0x8000ffffu);
    CHECK(surface->color[0] == 0x80ffff00u);
    return 0;
}

static int checkTextureBlending(SySurface* surface)
{
    const u8 pixels[] = {255, 255, 255, 0, 128, 0, 0, 128};
    float vertices[] = {-1, -1, 1, -1, -1, 1, 1, 1};
    float textureCoordinates[] = {0, 0, 1, 0, 0, 1, 1, 1};
    sy_glEnableClientState(GL_VERTEX_ARRAY);
    sy_glVertexPointer(2, GL_FLOAT, 0, vertices);
    sy_glEnableClientState(GL_TEXTURE_COORD_ARRAY);
    sy_glTexCoordPointer(2, GL_FLOAT, 0, textureCoordinates);
    sy_glEnable(GL_TEXTURE_2D);
    sy_glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 2, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    sy_glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    u8 readPixels[8];
    sy_glReadPixels(7, 0, 2, 1, GL_RGBA, GL_UNSIGNED_BYTE, readPixels);
    CHECK(!memcmp(pixels, readPixels, sizeof(readPixels)));

    /* A half-transparent premultiplied red over quarter-transparent blue. */
    sy_glClearColor(0, 0, 64.0f / 255, 64.0f / 255);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    sy_glEnable(GL_BLEND);
    sy_glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
    sy_glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    CHECK(surface->color[8] == 0xa0800020u);
    return 0;
}

static int checkDepthBuffer(SySurface* surface)
{
    int centerIndex = 8 * 16 + 8;
    CHECK(surface->depth);
    sy_glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    sy_glEnable(GL_DEPTH_TEST);
    sy_glEnable(GL_ALPHA_TEST);
    sy_glAlphaFunc(0x0204 /* GL_GREATER */, 0.5f);
    sy_glColor4f(1, 0, 0, 0.25f);
    drawTriangle(-0.9f);
    CHECK(surface->color[centerIndex] == 0 && surface->depth[centerIndex] == 65535);
    /* White used to collide with the signed discard sentinel. */
    sy_glColor4f(1, 1, 1, 1);
    drawTriangle(-0.5f);
    u16 nearDepth = surface->depth[centerIndex];
    CHECK(surface->color[centerIndex] == 0xffffffffu && nearDepth > 16000 && nearDepth < 17000);
    sy_glColor4f(0, 1, 0, 1);
    drawTriangle(0.5f);
    CHECK(surface->color[centerIndex] == 0xffffffffu && surface->depth[centerIndex] == nearDepth);
    sy_glClear(GL_DEPTH_BUFFER_BIT);
    drawTriangle(0.5f);
    CHECK(surface->color[centerIndex] == 0xff00ff00u && surface->depth[centerIndex] > 49000 &&
          surface->depth[centerIndex] < 50000);
    return 0;
}

static int checkPixmapCopy(SySurface* drawSurface)
{
    u32 nativePixels[256] = {0};
    nativePixels[15 * 16] = 0x40112233u;
    SySurface* readSurface =
        sy_eglCreatePixmapSurface(SY_DISPLAY, (EGLConfig)3, nativePixels, NULL);
    CHECK(readSurface && sy_eglMakeCurrent(SY_DISPLAY, drawSurface, readSurface, thread.ctx));
    sy_glClearColor(1, 0, 0, 1);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    u8 pixel[4];
    sy_glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    CHECK(drawSurface->color[0] == 0xffff0000u);
    CHECK(pixel[0] == 0x11 && pixel[1] == 0x22 && pixel[2] == 0x33 && pixel[3] == 0x40);
    sy_glCopyTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 0, 0, 1, 1, 0);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0x40112233u);
    nativePixels[15 * 16] = 0x80778899u;
    CHECK(sy_eglWaitNative(0));
    sy_glCopyTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 0, 0, 1, 1);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0x80778899u);
    sy_glCopyTexImage2D(GL_TEXTURE_2D, 0, GL_RGB, 0, 0, 1, 1, 0);
    CHECK(thread.ctx->unit[0].bound->data[0] == 0xff778899u);

    CHECK(sy_eglMakeCurrent(SY_DISPLAY, readSurface, readSurface, thread.ctx));
    sy_glClearColor(0, 1, 0, 0.5f);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    CHECK(sy_eglWaitNative(0));
    CHECK(sy_eglWaitGL());
    CHECK(nativePixels[0] == 0x8000ff00u);
    /* A clean cached surface must not overwrite a newer native icon. */
    nativePixels[0] = 0x20445566u;
    CHECK(sy_eglDestroySurface(SY_DISPLAY, readSurface));
    CHECK(nativePixels[0] == 0x20445566u);
    return 0;
}

static int checkOpaqueSurface(SySurface* surface)
{
    /* A non-alpha config still has an implicit opaque destination. */
    int alphaBits = 8;
    u8 pixel[4];
    sy_glGetIntegerv(GL_ALPHA_BITS, &alphaBits);
    CHECK(!surface->hasAlpha && alphaBits == 0);
    sy_glClearColor(0, 0, 1, 0);
    sy_glClear(GL_COLOR_BUFFER_BIT);
    sy_glEnable(GL_BLEND);
    sy_glBlendFunc(GL_DST_ALPHA, GL_ZERO);
    sy_glColor4f(1, 0, 0, 0);
    drawTriangle(0);
    sy_glReadPixels(8, 8, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    CHECK(pixel[0] == 255 && !pixel[1] && !pixel[2] && pixel[3] == 255);
    return 0;
}

int main(int argumentCount, char** arguments)
{
    CHECK(argumentCount == 2);
    if (!strcmp(arguments[1], "selectors"))
    {
        return checkTextureSelectors();
    }
    const EGLint size[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
    CHECK(sy_eglInitialize(SY_DISPLAY, NULL, NULL));
    EGLConfig configuration;
    if (!strcmp(arguments[1], "rgb"))
    {
        configuration = (EGLConfig)1;
    }
    else
    {
        configuration = (EGLConfig)3;
    }
    EGLContext context = sy_eglCreateContext(SY_DISPLAY, configuration, NULL, NULL);
    SySurface* surface = sy_eglCreatePbufferSurface(SY_DISPLAY, configuration, size);
    CHECK(context && surface && sy_eglMakeCurrent(SY_DISPLAY, surface, surface, context));
    if (!strcmp(arguments[1], "rgb"))
    {
        CHECK(!checkOpaqueSurface(surface));
    }
    else if (!strcmp(arguments[1], "rgba"))
    {
        CHECK(!checkAlphaMask(surface));
    }
    else if (!strcmp(arguments[1], "texture"))
    {
        CHECK(!checkTextureBlending(surface));
    }
    else if (!strcmp(arguments[1], "depth"))
    {
        CHECK(!checkDepthBuffer(surface));
    }
    else if (!strcmp(arguments[1], "pixmap"))
    {
        CHECK(!checkPixmapCopy(surface));
    }
    else
    {
        return 2;
    }
    CHECK(sy_glGetError() == GL_NO_ERROR);
    CHECK(sy_eglDestroySurface(SY_DISPLAY, surface));
    CHECK(sy_eglDestroyContext(SY_DISPLAY, context));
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
