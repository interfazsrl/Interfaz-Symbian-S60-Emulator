"""Keep the N95 M3G renderer's texture selectors separate in the staged GLES source.

The rasterizer has one sampler. Some M3G scenes set up the first texture,
then explicitly disable the second unit and its client array. Aliasing those
two selectors drops the first texture, leaving flat vertex colors.
"""

import re
from pathlib import Path


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Unexpected GLES source near {old.splitlines()[0]!r}.")
    return source.replace(old, new)


_STATE = """typedef struct {
    float tex[TEX_DEPTH][16];
    int texTop;
    float texcoord[4];
    SyArray ta;
    int texture2D;
    SyTex* bound;
    GLenum envMode;
    float envColor[4];
} SyTextureUnit;

"""


def _header(source):
    source = _once(source, "typedef struct SyContext\n", _STATE + "typedef struct SyContext\n")
    source = _once(
        source,
        "float tex[TEX_DEPTH][16]; int texTop;",
        """SyTextureUnit unit[2];
    unsigned activeTexture;
    unsigned clientTexture;""",
    )
    source = _once(source, "SyArray va, ca, na, ta;", "SyArray va, ca, na;")
    for line in (
        "float texcoord[4];",
        "int texture2D;",
        "SyTex* bound;",
        "GLenum envMode; float envColor[4];",
    ):
        source, count = re.subn(r"(?m)^\t" + re.escape(line) + r".*\n", "", source)
        if count != 1:
            raise ValueError("Unexpected GLES context fields.")
    return source


_SELECTORS = """void sy_glActiveTexture(GLenum unit)
{
    SyContext* context = sy_cur();
    if (!context) {
        return;
    }
    if (unit - GL_TEXTURE0 >= 2u) {
        sy_seterr(context, GL_INVALID_ENUM);
        return;
    }
    context->activeTexture = unit - GL_TEXTURE0;
}

void sy_glClientActiveTexture(GLenum unit)
{
    SyContext* context = sy_cur();
    if (!context) {
        return;
    }
    if (unit - GL_TEXTURE0 >= 2u) {
        sy_seterr(context, GL_INVALID_ENUM);
        return;
    }
    context->clientTexture = unit - GL_TEXTURE0;
}

"""


def _textures(source):
    start = source.index("void sy_glActiveTexture(")
    end = source.index("void sy_glPixelStorei(", start)
    source = source[:start] + _SELECTORS + source[end:]
    source = _once(
        source,
        "\tc->bound = &c->defaultTex;\n",
        "\tc->unit[0].bound = &c->defaultTex;\n\tc->unit[1].bound = &c->defaultTex;\n",
    )
    source = _once(
        source,
        "c->envMode = GL_MODULATE;",
        "c->unit[0].envMode = GL_MODULATE;\n\tc->unit[1].envMode = GL_MODULATE;",
    )
    source = _once(
        source,
        "if (c->bound == t) c->bound = &c->defaultTex;",
        """for (int unitIndex = 0; unitIndex < 2; unitIndex = unitIndex + 1) {
            if (c->unit[unitIndex].bound == t) {
                c->unit[unitIndex].bound = &c->defaultTex;
            }
        }""",
    )
    return re.sub(
        r"c->(bound|texture2D|envMode|envColor)\b", r"c->unit[c->activeTexture].\1", source
    )


def _frontend(source):
    # State setters use the current selector. The vertex pipeline must use
    # the enabled unit, even if the last API call selected a different one.
    setup, draw = source.split("static void transform(", 1)
    setup = _once(
        setup,
        "const float* texm;",
        """const float* texm;
    const SyTextureUnit* sampler;""",
    )
    setup = _once(
        setup,
        "mat_identity(c->tex[0]);",
        """mat_identity(c->unit[0].tex[0]);
    mat_identity(c->unit[1].tex[0]);""",
    )
    setup = _once(
        setup,
        "c->texcoord[3] = 1.0f;",
        "c->unit[0].texcoord[3] = 1.0f;\n\tc->unit[1].texcoord[3] = 1.0f;",
    )
    setup = _once(
        setup,
        "c->ta.size = 4; c->ta.type = GL_FLOAT;",
        "c->unit[0].ta.size = 4;\n\tc->unit[1].ta.size = 4;\n"
        "\tc->unit[0].ta.type = GL_FLOAT;\n\tc->unit[1].ta.type = GL_FLOAT;",
    )
    setup = _once(
        setup,
        "(void)unit;",
        """if (unit - GL_TEXTURE0 >= 2u) {
        sy_seterr(c, GL_INVALID_ENUM);
        return;
    }""",
    )
    setup = setup.replace("c->texcoord[", "c->unit[unit - GL_TEXTURE0].texcoord[")
    setup = setup.replace("c->ta.", "c->unit[c->clientTexture].ta.")
    setup = setup.replace("&c->ta", "&c->unit[c->clientTexture].ta")
    setup = re.sub(r"c->(tex|texTop|bound|texture2D)\b", r"c->unit[c->activeTexture].\1", setup)
    setup = _once(
        setup,
        "case GL_TEXTURE_BINDING_2D:",
        """case 0x84E0:
        *v = GL_TEXTURE0 + c->activeTexture;
        break;
    case 0x84E1:
        *v = GL_TEXTURE0 + c->clientTexture;
        break;
    case GL_TEXTURE_BINDING_2D:""",
    )
    pipeline, trace = draw.split("static void trace_draw(", 1)
    pipeline = _once(
        pipeline,
        "const SyTex* t = c->bound;",
        """f->sampler = &c->unit[0];
    if (!c->unit[0].texture2D && c->unit[1].texture2D) {
        f->sampler = &c->unit[1];
    }
    const SyTex* t = f->sampler->bound;""",
    )
    pipeline = re.sub(
        r"c->(tex|texTop|texcoord|ta|texture2D|envMode|envColor)\b", r"f->sampler->\1", pipeline
    )
    trace = trace.replace("c->ta.", "c->unit[0].ta.")
    trace = re.sub(r"sy_cur\(\)->(texture2D|bound|envMode)\b", r"sy_cur()->unit[0].\1", trace)
    return setup + "static void transform(" + pipeline + "static void trace_draw(" + trace


def apply(source):
    """Update only a staged sygl directory after the frame logging fix."""
    source = Path(source)
    if "__builtin_return_address(1)" in (source / "gl.c").read_text(encoding="utf-8"):
        raise ValueError("Apply the graphics diagnostic fix to the staging directory first.")
    files = {"gl_int.h": _header, "tex.c": _textures, "gl.c": _frontend}
    updated = {
        name: edit((source / name).read_text(encoding="utf-8")) for name, edit in files.items()
    }
    for name, text in updated.items():
        (source / name).write_text(text, encoding="utf-8")
