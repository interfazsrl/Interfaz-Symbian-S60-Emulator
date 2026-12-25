/* Inserted after enqueue() in the local DCT4 ISI device. The phone renders
 * its own MIDI and WAV data. We only consume the advertised SDRAM buffer. */
#include "hw/core/boards.h"
#include "system/memory.h"

#define IFZ_SDRAM_BASE 0x0a000000u
#define IFZ_AUDIO_WORDS 1920
#define IFZ_AUDIO_RATE 16000
#define IFZ_PCM_MARKER 0x8000

static struct
{
    NgageIsiChan* channel;
    uint8_t header[10];
    uint32_t offset;
    int64_t nextRequest;
    bool pending;
} digitalAudio;

static void sendPhoneAudio(const uint8_t* packet, size_t size)
{
    const char* path = getenv("IFZ_MODEM_TONES");
    if (!path)
    {
        return;
    }
    int tonePipe = open(path, O_WRONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (tonePipe >= 0)
    {
        /* Each record fits in PIPE_BUF. Never block the emulated CPU. */
        ssize_t bytesWritten = write(tonePipe, packet, size);
        (void)bytesWritten;
        close(tonePipe);
    }
}

static void stopDigitalAudio(void)
{
    if (digitalAudio.channel)
    {
        const uint8_t stop[] = {IFZ_PCM_MARKER >> 8, 0};
        sendPhoneAudio(stop, sizeof(stop));
    }
    digitalAudio.channel = NULL;
    digitalAudio.pending = false;
}

static void startDigitalAudio(NgageIsiChan* channel, const uint8_t* message, uint32_t size)
{
    stopDigitalAudio();
    if (size != 24 || message[10] != 0x82 || message[11] != 2 || !getenv("IFZ_DCT4_AUDIO"))
    {
        return;
    }
    /* E8 20 supplies the size in words and two physical addresses. Always
     * request buffer zero. Never read MMIO or addresses beyond this board. */
    uint32_t capacity = lduw_be_p(message + 12) * 2u;
    uint32_t address = ldl_be_p(message + 14);
    uint32_t second = ldl_be_p(message + 18);
    if (address < IFZ_SDRAM_BASE || (address & 1) || capacity < IFZ_AUDIO_WORDS * 2 ||
        (uint64_t)address + capacity != second ||
        (uint64_t)(second - IFZ_SDRAM_BASE) + capacity > current_machine->ram_size)
    {
        return;
    }
    digitalAudio.channel = channel;
    digitalAudio.offset = address - IFZ_SDRAM_BASE;
    memcpy(digitalAudio.header, message, sizeof(digitalAudio.header));
    digitalAudio.nextRequest = g_get_monotonic_time();
}

static bool receiveDigitalAudio(NgageIsiChan* channel, const uint8_t* message, uint32_t size)
{
    if (message[9] == 0x20)
    {
        startDigitalAudio(channel, message, size);
        return false;
    }
    if (!digitalAudio.channel || channel != digitalAudio.channel)
    {
        return false;
    }
    if (message[9] == 0x2a)
    {
        stopDigitalAudio();
        return false;
    }
    if (message[9] != 0x23 && message[9] != 0x27)
    {
        return false;
    }
    if (size != 14 || message[10] != 0 || message[11] != 2)
    {
        stopDigitalAudio();
        return false;
    }
    uint32_t words = lduw_be_p(message + 12);
    if (words == 0 || words > IFZ_AUDIO_WORDS)
    {
        stopDigitalAudio();
        return false;
    }
    uint8_t packet[2 + IFZ_AUDIO_WORDS * 2];
    const uint8_t* memory = memory_region_get_ram_ptr(current_machine->ram);
    stw_be_p(packet, IFZ_PCM_MARKER | (words * 2));
    memcpy(packet + 2, memory + digitalAudio.offset, words * 2);
    sendPhoneAudio(packet, 2 + words * 2);

    /* Acknowledge the first block via the table (24). Subsequent blocks
     * (27) are responses to a buffer request (26), not end-of-play. */
    int64_t now = g_get_monotonic_time();
    if (message[9] == 0x27)
    {
        int64_t duration = (int64_t)words * G_USEC_PER_SEC / IFZ_AUDIO_RATE;
        digitalAudio.nextRequest = digitalAudio.nextRequest + duration;
        digitalAudio.nextRequest = MAX(now, digitalAudio.nextRequest);
    }
    digitalAudio.pending = true;
    return message[9] == 0x27;
}

bool ifzRequestAudio(void);
bool ifzRequestAudio(void)
{
    if (!digitalAudio.pending || !digitalAudio.channel->rx_pending ||
        g_get_monotonic_time() < digitalAudio.nextRequest)
    {
        return false;
    }
    NgageIsiReply request = {.resp = 0x26, .len = 2};
    enqueue(digitalAudio.channel, digitalAudio.header, sizeof(digitalAudio.header), &request);
    digitalAudio.pending = false;
    return true;
}
