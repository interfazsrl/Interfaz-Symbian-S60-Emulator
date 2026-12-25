/* Exercise the same shared, surfaceless contexts as syborg-gl. */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES/gl.h>
#include <stdio.h>
#include <string.h>

static EGLContext createAndVerifyContext(EGLDisplay display, EGLContext sharedContext,
                                         int majorVersion, const char* expectedVersionPrefix)
{
    const EGLint attributes[] = {EGL_CONTEXT_CLIENT_VERSION, majorVersion, EGL_NONE};
    EGLContext context = eglCreateContext(display, EGL_NO_CONFIG_KHR, sharedContext, attributes);
    if (!context || !eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, context))
    {
        fprintf(stderr, "%s context failed (EGL 0x%x)\n", expectedVersionPrefix, eglGetError());
        return EGL_NO_CONTEXT;
    }

    const char* version = (const char*)glGetString(GL_VERSION);
    if (!version || strncmp(version, expectedVersionPrefix, strlen(expectedVersionPrefix)) ||
        glGetError() != GL_NO_ERROR)
    {
        if (!version)
        {
            version = "no GL version";
        }
        fprintf(stderr, "Expected %s, got %s\n", expectedVersionPrefix, version);
        return EGL_NO_CONTEXT;
    }
    puts(version);
    return context;
}

int main(void)
{
    EGLDisplay display =
        eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
    if (!display || !eglInitialize(display, NULL, NULL) || !eglBindAPI(EGL_OPENGL_ES_API))
    {
        fprintf(stderr, "Surfaceless EGL initialization failed (0x%x)\n", eglGetError());
        return 1;
    }

    EGLContext deviceContext = createAndVerifyContext(display, EGL_NO_CONTEXT, 3, "OpenGL ES 3.");
    int sharedContextReady =
        deviceContext && createAndVerifyContext(display, deviceContext, 1, "OpenGL ES-CM 1.1");
    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglTerminate(display);
    if (!sharedContextReady)
    {
        return 1;
    }
    return 0;
}
