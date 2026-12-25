/* One optional, atomically published RGB888 sensor frame per EKA1 QEMU process.
 * Included before the vendor camera core's system headers on the Linux appliance. */
#ifndef IFZ_CAMERA_FRAME_H
#define IFZ_CAMERA_FRAME_H
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum
{
    cameraWidth = 640,
    cameraHeight = 480,
    frameLifetimeSeconds = 2
};

static uint8_t cameraPixels[cameraHeight][cameraWidth][3];
static bool cameraFrameAvailable;

static void createCameraMarker(const char* environmentVariable)
{
    const char* markerPath = getenv(environmentVariable);
    if (!markerPath || !*markerPath)
    {
        return;
    }

    int marker = open(markerPath, O_CREAT | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (marker >= 0)
    {
        close(marker);
    }
}

static bool isFreshCameraFrame(int frameFile)
{
    struct stat fileInfo;
    struct timespec currentTime;
    if (fstat(frameFile, &fileInfo) != 0 || !S_ISREG(fileInfo.st_mode) ||
        fileInfo.st_size != (off_t)sizeof(cameraPixels) ||
        clock_gettime(CLOCK_REALTIME, &currentTime) != 0)
    {
        return false;
    }

    const time_t oldestSecond = currentTime.tv_sec - frameLifetimeSeconds;
    return fileInfo.st_mtim.tv_sec <= currentTime.tv_sec &&
           (fileInfo.st_mtim.tv_sec > oldestSecond ||
            (fileInfo.st_mtim.tv_sec == oldestSecond &&
             fileInfo.st_mtim.tv_nsec >= currentTime.tv_nsec));
}

/* The writer replaces the whole file. Pin the inode from the freshness check
 * through the last read, then release it before the guest does any conversion. */
static bool readCameraFrame(void)
{
    const char* framePath = getenv("IFZ_CAMERA_FRAME");
    if (!framePath || !*framePath)
    {
        return false;
    }

    /* A request must reach the host even before the first frame exists. */
    createCameraMarker("IFZ_CAMERA_REQUEST");
    int frameFile = open(framePath, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (frameFile < 0)
    {
        return false;
    }

    size_t bytesRead = 0;
    if (isFreshCameraFrame(frameFile))
    {
        while (bytesRead < sizeof(cameraPixels))
        {
            ssize_t chunkSize = read(frameFile, (uint8_t*)&cameraPixels + bytesRead,
                                     sizeof(cameraPixels) - bytesRead);
            if (chunkSize < 0 && errno == EINTR)
            {
                continue;
            }
            if (chunkSize <= 0)
            {
                break;
            }
            bytesRead = bytesRead + (size_t)chunkSize;
        }
    }

    close(frameFile);
    if (bytesRead != sizeof(cameraPixels))
    {
        return false;
    }

    createCameraMarker("IFZ_CAMERA_RECEIPT");
    return true;
}

/* Qembian calls cam_pixel only inside the output bounds, including padded JPEG
 * blocks. It retains control of conversion, rotation, row headers and DMA. */
static inline void sampleCameraPixel(unsigned column, unsigned row, unsigned outputWidth,
                                     unsigned outputHeight, uint8_t pixel[3])
{
    unsigned sensorColumn = (uint64_t)column * cameraWidth / outputWidth;
    unsigned sensorRow = (uint64_t)row * cameraHeight / outputHeight;

    memcpy(pixel, cameraPixels[sensorRow][sensorColumn], 3);
}
#endif
