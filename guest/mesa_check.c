/* Exercise the same shared, surfaceless contexts as syborg-gl. */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES/gl.h>
#include <stdio.h>
#include <string.h>

static EGLContext check(EGLDisplay display, EGLContext share, int major, const char *expected)
{
    const EGLint attrs[] = { EGL_CONTEXT_CLIENT_VERSION, major, EGL_NONE };
    EGLContext ctx = eglCreateContext(display, EGL_NO_CONFIG_KHR, share, attrs);
    if (!ctx || !eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) {
        fprintf(stderr, "%s context failed (EGL 0x%x)\n", expected, eglGetError());
        return EGL_NO_CONTEXT;
    }
    const char *version = (const char *)glGetString(GL_VERSION);
    if (!version || strncmp(version, expected, strlen(expected)) || glGetError() != GL_NO_ERROR) {
        fprintf(stderr, "Expected %s, got %s\n", expected, version ? version : "no GL version");
        return EGL_NO_CONTEXT;
    }
    puts(version);
    return ctx;
}

int main(void)
{
    EGLDisplay display = eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
    if (!display || !eglInitialize(display, NULL, NULL) || !eglBindAPI(EGL_OPENGL_ES_API)) {
        fprintf(stderr, "Surfaceless EGL initialization failed (0x%x)\n", eglGetError());
        return 1;
    }
    EGLContext device = check(display, EGL_NO_CONTEXT, 3, "OpenGL ES 3.");
    int ok = device && check(display, device, 1, "OpenGL ES-CM 1.1");
    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglTerminate(display);
    return ok ? 0 : 1;
}
