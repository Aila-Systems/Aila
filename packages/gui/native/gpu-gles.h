#ifndef AILA_GUI_GLES_H
#define AILA_GUI_GLES_H

#include <stddef.h>

/* The GLES2 ABI used by the compositor. Keep it independent of the
 * system's optional development headers and link-time libraries. */
typedef unsigned int GLenum, GLuint;
typedef unsigned char GLboolean, GLubyte;
typedef int GLint, GLsizei;
typedef float GLfloat;
typedef ptrdiff_t GLsizeiptr;
typedef char GLchar;

enum {
    GL_ALPHA = 0x1906,
    GL_ARRAY_BUFFER = 0x8892,
    GL_BLEND = 0x0BE2,
    GL_CLAMP_TO_EDGE = 0x812F,
    GL_COMPILE_STATUS = 0x8B81,
    GL_CULL_FACE = 0x0B44,
    GL_DEPTH_TEST = 0x0B71,
    GL_DITHER = 0x0BD0,
    GL_FALSE = 0,
    GL_FLOAT = 0x1406,
    GL_FRAGMENT_SHADER = 0x8B30,
    GL_FUNC_ADD = 0x8006,
    GL_HIGH_FLOAT = 0x8DF2,
    GL_LINK_STATUS = 0x8B82,
    GL_MAX_TEXTURE_SIZE = 0x0D33,
    GL_NEAREST = 0x2600,
    GL_NO_ERROR = 0,
    GL_ONE = 1,
    GL_ONE_MINUS_SRC_ALPHA = 0x0303,
    GL_R8 = 0x8229,
    GL_RED = 0x1903,
    GL_SCISSOR_TEST = 0x0C11,
    GL_SRC_ALPHA = 0x0302,
    GL_STENCIL_TEST = 0x0B90,
    GL_STREAM_DRAW = 0x88E0,
    GL_TEXTURE0 = 0x84C0,
    GL_TEXTURE_2D = 0x0DE1,
    GL_TEXTURE_MAG_FILTER = 0x2800,
    GL_TEXTURE_MIN_FILTER = 0x2801,
    GL_TEXTURE_WRAP_S = 0x2802,
    GL_TEXTURE_WRAP_T = 0x2803,
    GL_TRIANGLES = 0x0004,
    GL_TRUE = 1,
    GL_UNPACK_ALIGNMENT = 0x0CF5,
    GL_UNSIGNED_BYTE = 0x1401,
    GL_VERSION = 0x1F02,
    GL_VERTEX_SHADER = 0x8B31,
};

#define GUI_GLES_SYMBOLS(X) \
    X(void, ActiveTexture, (GLenum texture)) \
    X(void, AttachShader, (GLuint program, GLuint shader)) \
    X(void, BindAttribLocation, (GLuint program, GLuint index, const GLchar *name)) \
    X(void, BindBuffer, (GLenum target, GLuint buffer)) \
    X(void, BindTexture, (GLenum target, GLuint texture)) \
    X(void, BlendEquation, (GLenum mode)) \
    X(void, BlendFuncSeparate, (GLenum sfactorRGB, GLenum dfactorRGB, GLenum sfactorAlpha, GLenum dfactorAlpha)) \
    X(void, BufferData, (GLenum target, GLsizeiptr size, const void *data, GLenum usage)) \
    X(void, ColorMask, (GLboolean red, GLboolean green, GLboolean blue, GLboolean alpha)) \
    X(void, CompileShader, (GLuint shader)) \
    X(GLuint, CreateProgram, (void)) \
    X(GLuint, CreateShader, (GLenum type)) \
    X(void, DeleteBuffers, (GLsizei n, const GLuint *buffers)) \
    X(void, DeleteProgram, (GLuint program)) \
    X(void, DeleteShader, (GLuint shader)) \
    X(void, DeleteTextures, (GLsizei n, const GLuint *textures)) \
    X(void, Disable, (GLenum cap)) \
    X(void, DrawArrays, (GLenum mode, GLint first, GLsizei count)) \
    X(void, Enable, (GLenum cap)) \
    X(void, EnableVertexAttribArray, (GLuint index)) \
    X(void, GenBuffers, (GLsizei n, GLuint *buffers)) \
    X(void, GenTextures, (GLsizei n, GLuint *textures)) \
    X(GLenum, GetError, (void)) \
    X(void, GetIntegerv, (GLenum pname, GLint *data)) \
    X(void, GetProgramiv, (GLuint program, GLenum pname, GLint *params)) \
    X(void, GetShaderiv, (GLuint shader, GLenum pname, GLint *params)) \
    X(const GLubyte *, GetString, (GLenum name)) \
    X(GLint, GetUniformLocation, (GLuint program, const GLchar *name)) \
    X(void, LinkProgram, (GLuint program)) \
    X(void, PixelStorei, (GLenum pname, GLint param)) \
    X(void, ShaderSource, (GLuint shader, GLsizei count, const GLchar *const*string, const GLint *length)) \
    X(void, TexImage2D, (GLenum target, GLint level, GLint internalformat, GLsizei width, GLsizei height, GLint border, GLenum format, GLenum type, const void *pixels)) \
    X(void, TexParameteri, (GLenum target, GLenum pname, GLint param)) \
    X(void, TexSubImage2D, (GLenum target, GLint level, GLint xoffset, GLint yoffset, GLsizei width, GLsizei height, GLenum format, GLenum type, const void *pixels)) \
    X(void, Uniform1f, (GLint location, GLfloat v0)) \
    X(void, Uniform1i, (GLint location, GLint v0)) \
    X(void, UseProgram, (GLuint program)) \
    X(void, VertexAttribPointer, (GLuint index, GLint size, GLenum type, GLboolean normalized, GLsizei stride, const void *pointer)) \
    X(void, Viewport, (GLint x, GLint y, GLsizei width, GLsizei height))

#define GUI_GLES_PRECISION_SYMBOL(X) \
    X(void, GetShaderPrecisionFormat, (GLenum shadertype, GLenum precisiontype, GLint *range, GLint *precision))

#define GUI_GL_VERTEX_ARRAY_SYMBOLS(X) \
    X(void, BindVertexArray, (GLuint array)) \
    X(void, DeleteVertexArrays, (GLsizei n, const GLuint *arrays)) \
    X(void, GenVertexArrays, (GLsizei n, GLuint *arrays))

#endif
