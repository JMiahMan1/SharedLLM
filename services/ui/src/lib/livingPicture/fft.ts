/**
 * Small radix-2 FFT for phase correlation. Pure maths, no browser APIs.
 * Sizes must be powers of two; callers pad with nextPow2.
 */

/** Smallest power of two >= n. */
export function nextPow2(n: number): number {
  let p = 1;
  while (p < n) p *= 2;
  return p;
}

/**
 * In-place 1D radix-2 FFT on interleaved-free re/im arrays of length 2^k.
 * inverse = true computes the inverse transform (without 1/N scaling).
 */
export function fft1d(re: Float64Array, im: Float64Array, inverse = false): void {
  const n = re.length;
  if (n < 2) return;
  // Bit-reversal permutation.
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) {
      j ^= bit;
    }
    j ^= bit;
    if (i < j) {
      let t = re[i];
      re[i] = re[j];
      re[j] = t;
      t = im[i];
      im[i] = im[j];
      im[j] = t;
    }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = ((inverse ? 2 : -2) * Math.PI) / len;
    const wRe = Math.cos(ang);
    const wIm = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let curRe = 1;
      let curIm = 0;
      const half = len >> 1;
      for (let k = 0; k < half; k++) {
        const a = i + k;
        const b = a + half;
        const tRe = curRe * re[b] - curIm * im[b];
        const tIm = curRe * im[b] + curIm * re[b];
        re[b] = re[a] - tRe;
        im[b] = im[a] - tIm;
        re[a] += tRe;
        im[a] += tIm;
        const nextRe = curRe * wRe - curIm * wIm;
        curIm = curRe * wIm + curIm * wRe;
        curRe = nextRe;
      }
    }
  }
  if (inverse) {
    for (let i = 0; i < n; i++) {
      re[i] /= n;
      im[i] /= n;
    }
  }
}

/**
 * In-place 2D FFT of a w x h real or complex plane stored row-major.
 * Rows are then columns; both must be powers of two.
 */
export function fft2d(re: Float64Array, im: Float64Array, width: number, height: number, inverse = false): void {
  const rowRe = new Float64Array(width);
  const rowIm = new Float64Array(width);
  for (let y = 0; y < height; y++) {
    const off = y * width;
    rowRe.set(re.subarray(off, off + width));
    rowIm.set(im.subarray(off, off + width));
    fft1d(rowRe, rowIm, inverse);
    re.set(rowRe, off);
    im.set(rowIm, off);
  }
  const colRe = new Float64Array(height);
  const colIm = new Float64Array(height);
  for (let x = 0; x < width; x++) {
    for (let y = 0; y < height; y++) {
      colRe[y] = re[y * width + x];
      colIm[y] = im[y * width + x];
    }
    fft1d(colRe, colIm, inverse);
    for (let y = 0; y < height; y++) {
      re[y * width + x] = colRe[y];
      im[y * width + x] = colIm[y];
    }
  }
}

/** Separable Hann window of size w x h, stored row-major. */
export function hannWindow(width: number, height: number): Float64Array {
  const win = new Float64Array(width * height);
  const wx = new Float64Array(width);
  const wy = new Float64Array(height);
  for (let x = 0; x < width; x++) wx[x] = 0.5 - 0.5 * Math.cos((2 * Math.PI * x) / (width - 1 || 1));
  for (let y = 0; y < height; y++) wy[y] = 0.5 - 0.5 * Math.cos((2 * Math.PI * y) / (height - 1 || 1));
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) win[y * width + x] = wx[x] * wy[y];
  }
  return win;
}
