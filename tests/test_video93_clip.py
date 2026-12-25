"""Exercise the native recorder with an in-memory Symbian file server."""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

HEADER = Path(__file__).resolve().parents[1] / "guest/video93_clip.h"
CXX = shutil.which("g++") or shutil.which("clang++")

SHIM = r"""
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>

typedef int TInt;
typedef bool TBool;
typedef unsigned TUint32;
typedef unsigned TUint;
typedef unsigned char TUint8;

const int KMaxFileName = 256;
const int KMaxTInt = 2147483647;
const int KErrNone = 0;
const int KErrNotFound = -1;
const int KErrNotReady = -2;
const int KErrBadName = -3;
const int KErrAlreadyExists = -4;
const int KErrOverflow = -5;
const int KErrCorrupt = -6;
const int EFileWrite = 1;
const int EFileShareExclusive = 2;
const int ESeekStart = 0;
const int ELeave = 0;
const bool ETrue = true;
const bool EFalse = false;

struct CBase
{
    static void* operator new(size_t byteCount, int)
    {
        return calloc(1, byteCount);
    }

    static void operator delete(void* allocation)
    {
        free(allocation);
    }
};

struct User
{
    static void Leave(int errorCode)
    {
        throw errorCode;
    }

    static void LeaveIfError(int errorCode)
    {
        if (errorCode < 0)
        {
            throw errorCode;
        }
    }
};

struct TDesC : std::string
{
    TInt Length() const
    {
        return size();
    }

    void Copy(const TDesC& path)
    {
        assign(path);
    }
};

typedef TDesC TFileName;

struct TDesC8 : TDesC
{
    TUint8 operator[](int index) const
    {
        return at(index);
    }
};

template <int Capacity> struct TBuf8 : TDesC8
{
    TInt MaxLength() const
    {
        return Capacity;
    }

    void Zero()
    {
        clear();
    }

    void Append(TUint8 value)
    {
        assert(size() < Capacity);
        push_back(value);
    }
};

template <class Element> struct RArray : std::vector<Element>
{
    int Count() const
    {
        return this->size();
    }

    int Append(Element element)
    {
        this->push_back(element);
        return 0;
    }

    void Remove(int index)
    {
        this->erase(this->begin() + index);
    }

    void Close()
    {
    }
};

static bool fileExists;
static std::string fileContents;

struct RSessionBase
{
    void Close()
    {
    }
};

struct RFs : RSessionBase
{
    int Connect()
    {
        return 0;
    }

    void Close()
    {
    }

    void Delete(const TDesC&)
    {
        fileContents.clear();
        fileExists = false;
    }
};

struct RFile
{
    size_t filePosition;

    int Open(RFs&, const TDesC& path, int mode)
    {
        assert(path == "clip.mp4" && mode == 3);
        if (fileExists)
        {
            return KErrNone;
        }
        return KErrNotFound;
    }

    int Create(RFs&, const TDesC&, int)
    {
        assert(!fileExists);
        fileExists = true;
        return 0;
    }

    int Seek(int, int& offset)
    {
        filePosition = offset;
        return 0;
    }

    int Size(int& byteCount)
    {
        byteCount = fileContents.size();
        return 0;
    }

    int SetSize(int byteCount)
    {
        fileContents.resize(byteCount);
        return 0;
    }

    int Write(const TDesC8& data)
    {
        fileContents.replace(filePosition, data.size(), data);
        filePosition = filePosition + data.size();
        return 0;
    }

    int Flush()
    {
        return 0;
    }

    void Close()
    {
    }
};
"""

HARNESS = r"""
#include "video93_clip.h"

int main()
{
    TDesC path;
    path.assign("clip.mp4");
    TDesC8 jpegFrame;
    std::ifstream inputFile("frame.jpg", std::ios::binary);
    jpegFrame.assign(std::istreambuf_iterator<char>(inputFile), std::istreambuf_iterator<char>());

    CVideo93Clip* clip = CVideo93Clip::NewL(path, 0);
    assert(!fileExists);
    try
    {
        clip->FinishL(0);
        assert(false);
    }
    catch (int errorCode)
    {
        assert(errorCode == KErrNotReady);
    }
    try
    {
        clip->AppendL(TDesC8(), 0);
        assert(false);
    }
    catch (int errorCode)
    {
        assert(errorCode == KErrCorrupt);
    }
    assert(!fileExists);
    clip->AppendL(jpegFrame, 0);
    delete clip;
    assert(!fileExists);

    fileExists = true;
    fileContents = "older video";
    clip = CVideo93Clip::NewL(path, 0);
    try
    {
        clip->AppendL(jpegFrame, 0);
        assert(false);
    }
    catch (int errorCode)
    {
        assert(errorCode == KErrAlreadyExists);
    }
    delete clip;
    assert(fileContents == "older video");

    fileContents.clear();
    int byteLimit = 579 + 100 * (12 + jpegFrame.Length());
    clip = CVideo93Clip::NewL(path, byteLimit);
    for (int frameIndex = 0; frameIndex < 100; frameIndex = frameIndex + 1)
    {
        clip->AppendL(jpegFrame, 100 * frameIndex + frameIndex % 2);
    }
    try
    {
        clip->AppendL(jpegFrame, 10000);
        assert(false);
    }
    catch (int errorCode)
    {
        assert(errorCode == KErrOverflow);
    }
    clip->FinishL(10000);
    clip->FinishL(10001);
    delete clip;
    assert(int(fileContents.size()) == byteLimit);

    std::ofstream outputFile("clip.mp4", std::ios::binary);
    outputFile.write(fileContents.data(), fileContents.size());
}
"""


def frame():
    """A flat 640x480 grayscale JPEG with one zero DC and one EOB code per block."""

    def marker(tag, data):
        return struct.pack(">BBH", 255, tag, len(data) + 2) + data

    table = bytes([1]) + bytes(16)
    return (
        b"\xff\xd8"
        + marker(219, bytes(1) + bytes([1]) * 64)
        + marker(192, bytes.fromhex("08 01e0 0280 01 01 11 00"))
        + marker(196, bytes(1) + table + b"\x10" + table)
        + marker(218, bytes.fromhex("01 01 00 00 3f 00"))
        + bytes(640 * 480 // 256)
        + b"\xff\xd9"
    )


def render(temporaryPath):
    (temporaryPath / "e32base.h").write_text(SHIM)
    (temporaryPath / "f32file.h").touch()
    (temporaryPath / "test.cpp").write_text(HARNESS)
    (temporaryPath / "frame.jpg").write_bytes(frame())
    exe = temporaryPath / "test.exe"
    subprocess.run(
        [
            CXX,
            "-std=c++98",
            "-I",
            temporaryPath,
            "-I",
            HEADER.parent,
            temporaryPath / "test.cpp",
            "-o",
            exe,
        ],
        check=True,
        timeout=30,
    )
    subprocess.run([exe], cwd=temporaryPath, check=True, timeout=10)
    return temporaryPath / "clip.mp4"


class VideoClip(unittest.TestCase):
    @unittest.skipUnless(CXX, "A C++ compiler is needed for the native writer test")
    def testRecordLimitAndVariableFrameTiming(self):
        with tempfile.TemporaryDirectory() as temporaryPath:
            path = render(Path(temporaryPath))
            data = path.read_bytes()
            self.assertEqual(data[4:12], b"ftypisom")
            self.assertEqual(data[28:32], b"mdat")
            self.assertEqual(data[32 : 32 + 100 * len(frame())], frame() * 100)

            def boxes(position, end):
                while position < end:
                    size, tag = struct.unpack_from(">I4s", data, position)
                    self.assertGreaterEqual(size, 8)
                    if tag in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"dinf"):
                        boxes(position + 8, position + size)
                    position = position + size
                self.assertEqual(position, end)

            boxes(0, len(data))
            position = data.index(b"stts") + 8
            self.assertEqual(struct.unpack_from(">IIIII", data, position), (100, 1, 101, 1, 99))
            if shutil.which("ffprobe"):
                output = subprocess.check_output(
                    ["ffprobe", "-v", "error", "-show_streams", "-of", "json", path], timeout=15
                )
                (stream,) = json.loads(output)["streams"]
                self.assertEqual(stream["codec_name"], "mjpeg")
                self.assertEqual((stream["width"], stream["height"]), (640, 480))
                self.assertEqual(float(stream["duration"]), 10.0)
                self.assertEqual(int(stream["nb_frames"]), 100)


if __name__ == "__main__":
    unittest.main()
