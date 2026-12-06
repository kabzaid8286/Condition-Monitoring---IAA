#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

static void fft_radix2_real(const float* in, int N, float* mag_out) {
  std::vector<float> re(N), im(N, 0.0f);
  const float two_pi = 6.2831853071795864769f;
  // Hann window + DC removal
  double mean = 0.0;
  for (int i = 0; i < N; ++i) mean += in[i];
  mean /= N;
  for (int i = 0; i < N; ++i) {
    float w = 0.5f * (1.0f - cosf(two_pi * i / (N - 1)));
    re[i] = (in[i] - (float)mean) * w;
  }

  // Bit-reversal permutation
  int j = 0;
  for (int i = 0; i < N; ++i) {
    if (i < j) {
      std::swap(re[i], re[j]);
      std::swap(im[i], im[j]);
    }
    int m = N >> 1;
    while (m >= 1 && j >= m) {
      j -= m;
      m >>= 1;
    }
    j += m;
  }

  // Butterfly stages
  for (int len = 2; len <= N; len <<= 1) {
    float ang = -two_pi / len;
    float wlen_re = cosf(ang);
    float wlen_im = sinf(ang);
    for (int i = 0; i < N; i += len) {
      float w_re = 1.0f, w_im = 0.0f;
      int half = len >> 1;
      for (int k = 0; k < half; ++k) {
        float u_re = re[i + k];
        float u_im = im[i + k];
        float v_re = re[i + k + half] * w_re - im[i + k + half] * w_im;
        float v_im = re[i + k + half] * w_im + im[i + k + half] * w_re;
        re[i + k] = u_re + v_re;
        im[i + k] = u_im + v_im;
        re[i + k + half] = u_re - v_re;
        im[i + k + half] = u_im - v_im;
        float next_re = w_re * wlen_re - w_im * wlen_im;
        w_im = w_re * wlen_im + w_im * wlen_re;
        w_re = next_re;
      }
    }
  }

  // Single-sided magnitude (scaled by 2 / (N * 0.5) for Hann coherent gain)
  const float scale = 4.0f / N;
  for (int i = 0; i < N / 2; ++i) {
    mag_out[i] = sqrtf(re[i] * re[i] + im[i] * im[i]) * scale;
  }
  mag_out[0] *= 0.5f;
}

int main() {
  const int N = 1024;
  const float fs = 8000.0f;
  std::vector<float> sig(N), mag(N / 2);
  for (int i = 0; i < N; ++i) {
    float t = i / fs;
    sig[i] = 2.5f * sinf(2.0f * 3.14159265f * 250.0f * t) +
             1.2f * sinf(2.0f * 3.14159265f * 1750.0f * t);
  }
  fft_radix2_real(sig.data(), N, mag.data());

  int b1 = 0, b2 = 0;
  float m1 = 0, m2 = 0;
  for (int i = 1; i < N / 2; ++i) {
    float f = i * (fs / N);
    if (f < 1000.0f && mag[i] > m1) { m1 = mag[i]; b1 = i; }
    if (f >= 1000.0f && mag[i] > m2) { m2 = mag[i]; b2 = i; }
  }
  printf("Peak 1: bin=%d freq=%.2f Hz mag=%.3f (expected 250 Hz, 2.500)\n", b1, b1 * (fs / N), m1);
  printf("Peak 2: bin=%d freq=%.2f Hz mag=%.3f (expected 1750 Hz, 1.200)\n", b2, b2 * (fs / N), m2);

  // Off-bin test: 1000.5 Hz (halfway between bin 128=1000.0 Hz and bin 129=1007.8125 Hz)
  for (int i = 0; i < N; ++i) {
    float t = i / fs;
    sig[i] = 1.0f * sinf(2.0f * 3.14159265f * 1000.5f * t);
  }
  fft_radix2_real(sig.data(), N, mag.data());
  int boff = 0;
  float moff = 0.0f;
  for (int i = 1; i < N / 2; ++i) {
    if (mag[i] > moff) { moff = mag[i]; boff = i; }
  }
  printf("Off-bin 1000.5 Hz: bin=%d freq=%.2f Hz mag=%.3f (expected 1.000, error=%.1f%%)\n",
         boff, boff * (fs / N), moff, (1.0f - moff) * 100.0f);
  return 0;
}

