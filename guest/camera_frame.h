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

enum { IFZ_CAM_WIDTH = 640, IFZ_CAM_HEIGHT = 480 };
static uint8_t ifz_rgb[IFZ_CAM_HEIGHT][IFZ_CAM_WIDTH][3];
static bool ifz_live;

/* The writer replaces the whole file. Pin the inode from the freshness check
 * through the last read, then release it before the guest does any conversion. */
static bool ifz_read_frame(void)
{
    const char *path = getenv("IFZ_CAMERA_FRAME");
    struct stat st;
    struct timespec now;
    size_t used = 0;
    int fd;

    if (!path || !*path) {
        return false;
    }
    /* A request must reach the host even before the first frame exists. */
    const char *request = getenv("IFZ_CAMERA_REQUEST");
    if (request && *request) {
        int marker = open(request, O_CREAT | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (marker >= 0) {
            close(marker);
        }
    }
    fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) {
        return false;
    }
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
        st.st_size == (off_t)sizeof(ifz_rgb) &&
        clock_gettime(CLOCK_REALTIME, &now) == 0 &&
        st.st_mtim.tv_sec <= now.tv_sec &&
        (st.st_mtim.tv_sec > now.tv_sec - 2 ||
         (st.st_mtim.tv_sec == now.tv_sec - 2 && st.st_mtim.tv_nsec >= now.tv_nsec))) {
        while (used < sizeof(ifz_rgb)) {
            ssize_t n = read(fd, (uint8_t *)&ifz_rgb + used, sizeof(ifz_rgb) - used);
            if (n < 0 && errno == EINTR) {
                continue;
            }
            if (n <= 0) {
                break;
            }
            used += (size_t)n;
        }
    }
    close(fd);
    if (used == sizeof(ifz_rgb)) {
        const char *receipt = getenv("IFZ_CAMERA_RECEIPT");
        if (receipt && *receipt) {
            int ack = open(receipt, O_CREAT | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
            if (ack >= 0) {
                close(ack);
            }
        }
    }
    return used == sizeof(ifz_rgb);
}

/* cam_pixel is called only with x < w and y < h, including padded JPEG blocks.
 * Keep conversion, rotating sensors, row headers and all DMA limits in Qembian. */
static inline void ifz_sample(unsigned x, unsigned y, unsigned w, unsigned h, uint8_t rgb[3])
{
    unsigned sx = (uint64_t)x * IFZ_CAM_WIDTH / w;
    unsigned sy = (uint64_t)y * IFZ_CAM_HEIGHT / h;

    memcpy(rgb, ifz_rgb[sy][sx], 3);
}
#endif
