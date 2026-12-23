const FRACTIONS = ['', '1/8', '1/4', '3/8', '1/2', '5/8', '3/4', '7/8'];

/** 2.4 tablespoons as a cook reads it: "2 3/8 tablespoons". Rounded to the nearest eighth. */
export function kitchen(value: number, one: string, many: string): string {
  const eighths = Math.max(1, Math.round(value * 8));
  const whole = Math.floor(eighths / 8);
  const text = [whole || '', FRACTIONS[eighths % 8]].filter(Boolean).join(' ');
  return `${text} ${eighths > 8 ? many : one}`;
}
