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
const int KMaxFileName=256,KMaxTInt=2147483647;
const int KErrNone=0, KErrNotFound=-1, KErrNotReady=-2, KErrBadName=-3,
          KErrAlreadyExists=-4, KErrOverflow=-5, KErrCorrupt=-6;
const int EFileWrite=1,EFileShareExclusive=2,ESeekStart=0,ELeave=0;
const bool ETrue=true,EFalse=false;
struct CBase {
    static void *operator new(size_t n,int) { return calloc(1,n); }
    static void operator delete(void* p) { free(p); }
};
struct User {
    static void Leave(int e) { throw e; }
    static void LeaveIfError(int e) { if(e<0) throw e; }
};
struct TDesC : std::string {
    TInt Length() const { return size(); }
    void Copy(const TDesC& path) { assign(path); }
};
typedef TDesC TFileName;
struct TDesC8 : TDesC {
    TUint8 operator[](int i) const { return at(i); }
};
template<int N> struct TBuf8 : TDesC8 {
    TInt MaxLength() const { return N; }
    void Zero() { clear(); }
    void Append(TUint8 v) { assert(size()<N); push_back(v); }
};
template<class T> struct RArray : std::vector<T> {
    int Count() const { return this->size(); }
    int Append(T x) { this->push_back(x); return 0; }
    void Remove(int i) { this->erase(this->begin()+i); }
    void Close() {}
};
static bool exists;
static std::string bytes;
struct RSessionBase { void Close() {} };
struct RFs : RSessionBase {
    int Connect() { return 0; }
    void Close() {}
    void Delete(const TDesC&) { bytes.clear(); exists=false; }
};
struct RFile {
    size_t pos;
    int Open(RFs&,const TDesC& path,int mode) {
        assert(path=="clip.mp4" && mode==3);
        return exists ? KErrNone : KErrNotFound;
    }
    int Create(RFs&,const TDesC&,int) { assert(!exists); exists=true; return 0; }
    int Seek(int,int& n) { pos=n; return 0; }
    int Size(int& n) { n=bytes.size(); return 0; }
    int SetSize(int n) { bytes.resize(n); return 0; }
    int Write(const TDesC8& b) {
        bytes.replace(pos,b.size(),b); pos+=b.size(); return 0;
    }
    int Flush() { return 0; }
    void Close() {}
};
"""

HARNESS = r"""
#include "video93_clip.h"
int main() {
    TDesC path; path.assign("clip.mp4");
    TDesC8 jpeg;
    std::ifstream input("frame.jpg",std::ios::binary);
    jpeg.assign(std::istreambuf_iterator<char>(input),std::istreambuf_iterator<char>());
    CVideo93Clip* c=CVideo93Clip::NewL(path,0);
    assert(!exists);
    try { c->FinishL(0); assert(false); } catch(int e) { assert(e==KErrNotReady); }
    try { c->AppendL(TDesC8(),0); assert(false); } catch(int e) { assert(e==KErrCorrupt); }
    assert(!exists);
    c->AppendL(jpeg,0);
    delete c;
    assert(!exists);

    exists=true; bytes="older video";
    c=CVideo93Clip::NewL(path,0);
    try { c->AppendL(jpeg,0); assert(false); } catch(int e) { assert(e==KErrAlreadyExists); }
    delete c;
    assert(bytes=="older video");

    bytes.clear();
    int limit=579+100*(12+jpeg.Length());
    c=CVideo93Clip::NewL(path,limit);
    for(int i=0;i<100;i++) c->AppendL(jpeg,100*i+i%2);
    try { c->AppendL(jpeg,10000); assert(false); } catch(int e) { assert(e==KErrOverflow); }
    c->FinishL(10000); c->FinishL(10001);
    delete c;
    assert(int(bytes.size())==limit);
    std::ofstream out("clip.mp4",std::ios::binary);
    out.write(bytes.data(),bytes.size());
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
