#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>

#include "AudioSignal.h"

#include <cmath>
#include <cstdint>
#include <atomic>
#include <cstring>
#include <system_error>
#include <thread>
#include <vector>

namespace {

// Tymczasowe wyciszenie wszystkich sygnałów dźwiękowych aplikacji.
constexpr bool audioSignalsEnabled = false;

// Audio format and signal timing used to construct the in-memory WAV data.
constexpr DWORD sampleRate = 44100;
#pragma pack(push, 1)
struct WaveHeader {
    char riffId[4];
    DWORD riffSize;
    char waveId[4];
    char formatId[4];
    DWORD formatSize;
    WORD audioFormat;
    WORD channelCount;
    DWORD samplesPerSecond;
    DWORD bytesPerSecond;
    WORD bytesPerSample;
    WORD bitsPerSample;
    char dataId[4];
    DWORD dataSize;
};
#pragma pack(pop)

static_assert(sizeof(WaveHeader) == 44);

/**
 * Buduje i odtwarza wskazaną liczbę krótkich piknięć.
 */
bool playBeeps(DWORD beepCount, double frequency, DWORD durationMs, DWORD gapMs) {
    constexpr double pi = 3.14159265358979323846;
    const DWORD sampleCount = sampleRate * durationMs / 1000;
    const DWORD gapSampleCount = sampleRate * gapMs / 1000;
    const DWORD sequenceSampleCount =
        sampleCount * beepCount + gapSampleCount * (beepCount - 1);
    std::vector<std::int16_t> samples(sequenceSampleCount, 0);
    for (DWORD beep = 0; beep < beepCount; ++beep) {
        const DWORD start = beep * (sampleCount + gapSampleCount);
        for (DWORD index = 0; index < sampleCount; ++index) {
            const double phase = 2.0 * pi * frequency * index / sampleRate;
            samples[start + index] =
                static_cast<std::int16_t>(12000.0 * std::sin(phase));
        }
    }

    WaveHeader header{
        {'R', 'I', 'F', 'F'},
        static_cast<DWORD>(
            sizeof(WaveHeader) + samples.size() * sizeof(std::int16_t) - 8),
        {'W', 'A', 'V', 'E'},
        {'f', 'm', 't', ' '},
        16,
        1,
        1,
        sampleRate,
        sampleRate * sizeof(std::int16_t),
        sizeof(std::int16_t),
        16,
        {'d', 'a', 't', 'a'},
        static_cast<DWORD>(samples.size() * sizeof(std::int16_t))
    };

    std::vector<std::uint8_t> wave(
        sizeof(header) + samples.size() * sizeof(std::int16_t));
    std::memcpy(wave.data(), &header, sizeof(header));
    std::memcpy(
        wave.data() + sizeof(header), samples.data(),
        samples.size() * sizeof(std::int16_t));
    return PlaySoundA(
        reinterpret_cast<LPCSTR>(wave.data()), nullptr, SND_MEMORY | SND_SYNC);
}

} // namespace

/**
 * Odtwarza dwa piknięcia po potwierdzonym zapisie sygnału do bazy.
 */
bool AudioSignal::playSignalSaved() {
    if (!audioSignalsEnabled) {
        return true;
    }

    return playBeeps(2, 1000.0, 120, 100);
}

/**
 * Odtwarza dwa piknięcia propozycji transakcji w osobnym wątku.
 */
bool AudioSignal::playTradeProposal() {
    static std::atomic_flag playing = ATOMIC_FLAG_INIT;
    if (playing.test_and_set()) {
        // Poprzedni dźwięk jeszcze trwa; kolejny nic nie wnosi.
        return true;
    }
    try {
        std::thread([] {
            playBeeps(2, 1000.0, 120, 100);
            playing.clear();
        }).detach();
    } catch (const std::system_error&) {
        // Nie udało się utworzyć wątku – zwalniamy blokadę i zgłaszamy błąd.
        playing.clear();
        return false;
    }
    return true;
}