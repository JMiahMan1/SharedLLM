// Herb illustrations - simple, pretty line drawings as inline SVG components
// One file containing all 11 herbs: chamomile, lavender, peppermint, lemon balm, echinacea, ginger, thyme, yarrow, nettle, hollyhock, mint

import React from 'react';

interface HerbIllustrationProps {
  size?: number;
  className?: string;
  'aria-hidden'?: boolean;
}

const createSvgComponent = (viewBox: string, paths: string[], name: string) => {
  const Component = React.forwardRef<SVGSVGElement, HerbIllustrationProps>(
    (props, ref) => {
      const { size = 48, className = '', 'aria-hidden': ariaHidden = true, ...rest } = props;
      return (
        <svg
          ref={ref}
          viewBox={viewBox}
          width={size}
          height={size}
          className={className}
          aria-hidden={ariaHidden}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          {...rest}
        >
          {paths.map((d, i) => <path key={i} d={d} />)}
        </svg>
      );
    }
  );
  Component.displayName = `Herb${name}`;
  return Component;
};

// Chamomile - daisy-like flowers with yellow centers and white petals
export const ChamomileIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Stem and leaves
    'M24 42 L24 18',
    'M24 30 L16 28',
    'M24 30 L32 28',
    'M24 22 L18 24',
    'M24 22 L30 24',
    // Flower 1 (top)
    'M24 18 L24 12',
    'M24 12 L20 10',
    'M24 12 L28 10',
    'M24 12 L22 6',
    'M24 12 L26 6',
    'M24 12 L19 13',
    'M24 12 L29 13',
    'M24 12 L21 16',
    'M24 12 L27 16',
    // Flower 2 (side)
    'M32 20 L36 16',
    'M36 16 L34 13',
    'M36 16 L38 13',
    'M36 16 L35 11',
    'M36 16 L37 11',
    'M36 16 L33 15',
    'M36 16 L39 15',
    // Flower 3 (other side)
    'M16 20 L12 16',
    'M12 16 L10 13',
    'M12 16 L14 13',
    'M12 16 L11 11',
    'M12 16 L13 11',
    'M12 16 L9 15',
    'M12 16 L15 15',
  ],
  'Chamomile'
);

// Lavender - tall spikes with small purple flowers
export const LavenderIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main stem
    'M24 42 L24 10',
    // Left flower spikes
    'M24 38 L18 34',
    'M18 34 L16 30 L18 26',
    'M18 34 L15 33 L17 29',
    'M18 34 L19 33 L17 29',
    // Right flower spikes
    'M24 38 L30 34',
    'M30 34 L32 30 L30 26',
    'M30 34 L33 33 L31 29',
    'M30 34 L27 33 L29 29',
    // Upper spikes
    'M24 24 L18 20',
    'M18 20 L16 16 L18 12',
    'M18 20 L15 19 L17 15',
    'M18 20 L19 19 L17 15',
    'M24 24 L30 20',
    'M30 20 L32 16 L30 12',
    'M30 20 L33 19 L31 15',
    'M30 20 L27 19 L29 15',
    // Top spike
    'M24 14 L24 8',
    'M24 12 L22 10 L24 6',
    'M24 12 L26 10 L24 6',
    // Leaves at bottom
    'M24 40 L16 38',
    'M24 40 L32 38',
    'M24 36 L18 38',
    'M24 36 L30 38',
  ],
  'Lavender'
);

// Peppermint - square stem with opposite leaves, flower spike at top
export const PeppermintIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Square-ish stem (offset lines)
    'M20 42 L20 10',
    'M28 42 L28 10',
    'M20 26 L28 26',
    'M20 18 L28 18',
    // Opposite leaves - bottom pair
    'M20 40 L12 36',
    'M20 40 L14 32',
    'M28 40 L36 36',
    'M28 40 L34 32',
    // Middle pair
    'M20 28 L12 26',
    'M20 28 L14 22',
    'M28 28 L36 26',
    'M28 28 L34 22',
    // Upper pair
    'M20 18 L12 18',
    'M20 18 L14 14',
    'M28 18 L36 18',
    'M28 18 L34 14',
    // Flower spike at top
    'M24 10 L24 6',
    'M24 10 L21 8',
    'M24 10 L27 8',
    'M21 8 L19 6',
    'M27 8 L29 6',
    'M24 8 L22 6',
    'M24 8 L26 6',
  ],
  'Peppermint'
);

// Lemon Balm - heart-shaped leaves, similar to mint but rounder
export const LemonBalmIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main stem
    'M24 42 L24 12',
    // Bottom leaves (heart-shaped pairs)
    'M24 40 L14 36 Q12 34 12 30 Q12 26 16 24 Q14 22 14 20 Q16 18 20 18',
    'M24 40 L34 36 Q36 34 36 30 Q36 26 32 24 Q34 22 34 20 Q32 18 28 18',
    // Middle leaves
    'M24 30 L14 26 Q12 24 12 20 Q12 16 16 14 Q14 12 14 10 Q16 8 20 8',
    'M24 30 L34 26 Q36 24 36 20 Q36 16 32 14 Q34 12 34 10 Q32 8 28 8',
    // Top leaves
    'M24 20 L16 16 Q14 14 14 12 Q14 10 18 10 Q18 8 20 8',
    'M24 20 L32 16 Q34 14 34 12 Q34 10 30 10 Q30 8 28 8',
    // Tiny flower clusters at leaf axils
    'M18 18 L16 16 L20 16 L18 14',
    'M30 18 L28 16 L32 16 L30 14',
    'M18 26 L16 24 L20 24 L18 22',
    'M30 26 L28 24 L32 24 L30 22',
  ],
  'LemonBalm'
);

// Echinacea - coneflower with prominent central cone and drooping petals
export const EchinaceaIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Stem
    'M24 42 L24 16',
    // Leaves
    'M24 36 L14 32',
    'M24 36 L16 28',
    'M24 36 L34 32',
    'M24 36 L32 28',
    'M24 26 L12 24',
    'M24 26 L14 20',
    'M24 26 L36 24',
    'M24 26 L34 20',
    // Central cone (dome)
    'M24 16 L20 10 Q24 6 28 10 L24 16',
    // Cone texture lines
    'M21 14 L20 11',
    'M23 13 L24 10',
    'M25 13 L26 10',
    'M27 14 L28 11',
    // Drooping petals
    'M24 16 L16 22 Q14 26 12 28',
    'M24 16 L32 22 Q34 26 36 28',
    'M24 16 L18 24 Q16 28 14 30',
    'M24 16 L30 24 Q32 28 34 30',
    'M24 16 L14 26 Q12 30 10 32',
    'M24 16 L34 26 Q36 30 38 32',
    // Lower petals
    'M24 18 L12 30 Q10 34 8 36',
    'M24 18 L36 30 Q38 34 40 36',
  ],
  'Echinacea'
);

// Ginger - knobby rhizome with shoots
export const GingerIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main rhizome body (knobby horizontal)
    'M12 30 Q16 26 24 28 Q32 30 36 28 Q40 26 42 30',
    'M12 34 Q16 38 24 36 Q32 34 36 36 Q40 38 42 34',
    // Knobs/segments
    'M18 28 L18 34',
    'M24 26 L24 36',
    'M30 28 L30 34',
    'M36 28 L36 34',
    // Shoots growing upward
    'M16 28 L14 16 Q12 12 16 10 Q20 8 22 10 Q24 12 22 16 L20 28',
    'M24 26 L26 14 Q28 10 32 10 Q36 12 34 16 L32 26',
    'M32 28 L34 18 Q36 14 38 14 Q40 16 38 20 L36 28',
    // Leaves on shoots
    'M18 16 L14 14',
    'M18 16 L22 14',
    'M28 12 L26 10',
    'M28 12 L30 10',
    'M36 16 L34 14',
    'M36 16 L38 14',
  ],
  'Ginger'
);

// Thyme - low woody stems with tiny leaves
export const ThymeIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main woody stems (spreading)
    'M24 42 L24 20',
    'M24 38 L12 30',
    'M24 38 L36 30',
    'M12 30 L8 18',
    'M36 30 L40 18',
    'M24 28 L16 22',
    'M24 28 L32 22',
    // Tiny opposite leaves all along stems
    'M24 40 L21 38 L27 38',
    'M24 36 L20 34 L28 34',
    'M24 32 L21 30 L27 30',
    'M24 28 L20 26 L28 26',
    'M24 24 L21 22 L27 22',
    'M24 20 L20 18 L28 18',
    'M12 30 L10 28 L14 28',
    'M12 30 L11 26 L13 26',
    'M8 18 L6 16 L10 16',
    'M36 30 L34 28 L38 28',
    'M36 30 L35 26 L37 26',
    'M40 18 L38 16 L42 16',
    // Tiny flower clusters at tips
    'M16 22 L15 20 L17 20 L16 18',
    'M32 22 L31 20 L33 20 L32 18',
    'M8 18 L7 16 L9 16 L8 14',
    'M40 18 L39 16 L41 16 L40 14',
  ],
  'Thyme'
);

// Yarrow - flat-topped flower clusters with feathery leaves
export const YarrowIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main stem
    'M24 42 L24 12',
    // Feathery leaves (bipinnate)
    'M24 38 L12 34 Q10 32 10 28 Q10 24 14 22 Q12 20 12 18 Q14 16 18 16',
    'M24 38 L36 34 Q38 32 38 28 Q38 24 34 22 Q36 20 38 18 Q36 16 32 16',
    'M24 30 L14 26 Q12 24 12 20 Q12 16 16 14 Q14 12 14 10 Q16 8 20 8',
    'M24 30 L34 26 Q36 24 36 20 Q36 16 32 14 Q34 12 34 10 Q32 8 28 8',
    'M24 22 L16 18 Q14 16 14 14 Q14 12 18 12 Q20 10 20 10',
    'M24 22 L32 18 Q34 16 34 14 Q34 12 30 12 Q28 10 28 10',
    // Flat-topped flower cluster (corymb)
    'M24 12 L20 10',
    'M24 12 L28 10',
    'M24 12 L22 8',
    'M24 12 L26 8',
    'M20 10 L18 8 L22 8',
    'M28 10 L30 8 L26 8',
    'M22 8 L21 6 L23 6',
    'M26 8 L25 6 L27 6',
  ],
  'Yarrow'
);

// Nettle - serrated leaves with stinging hairs, greenish flowers
export const NettleIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Main stem (square, with stinging hairs indicated)
    'M20 42 L20 8',
    'M28 42 L28 8',
    'M20 30 L28 30',
    'M20 20 L28 20',
    // Stinging hairs on stem
    'M20 38 L17 36',
    'M28 38 L31 36',
    'M20 28 L17 26',
    'M28 28 L31 26',
    'M20 18 L17 16',
    'M28 18 L31 16',
    // Opposite serrated leaves
    'M20 40 L8 36 Q6 34 6 30 Q6 26 10 24 Q8 22 8 20 Q10 18 14 18',
    'M28 40 L40 36 Q42 34 42 30 Q42 26 38 24 Q40 22 40 20 Q38 18 34 18',
    'M20 30 L8 26 Q6 24 6 20 Q6 16 10 14 Q8 12 8 10 Q10 8 14 8',
    'M28 30 L40 26 Q42 24 42 20 Q42 16 38 14 Q40 12 40 10 Q38 8 34 8',
    'M20 20 L12 16 Q10 14 10 10 Q10 6 14 6 Q16 4 18 6',
    'M28 20 L36 16 Q38 14 38 10 Q38 6 34 6 Q32 4 28 6',
    // Tiny flower clusters at leaf axils
    'M16 20 L15 18 L17 18 L16 16',
    'M32 20 L31 18 L33 18 L32 16',
    'M16 30 L15 28 L17 28 L16 26',
    'M32 30 L31 28 L33 28 L32 26',
  ],
  'Nettle'
);

// Hollyhock - tall spike with large open flowers
export const HollyhockIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Tall main stem
    'M24 42 L24 8',
    // Lower leaves (large, lobed)
    'M24 38 L10 34 Q8 32 8 28 Q8 24 12 22 Q10 20 10 18 Q12 16 18 16',
    'M24 38 L38 34 Q40 32 40 28 Q40 24 36 22 Q38 20 38 18 Q36 16 30 16',
    // Middle leaves
    'M24 28 L14 24 Q12 22 12 18 Q12 14 16 12 Q18 10 18 10',
    'M24 28 L34 24 Q36 22 36 18 Q36 14 32 12 Q30 10 30 10',
    // Upper leaves
    'M24 18 L18 14 Q16 12 16 10 Q16 8 20 8 Q22 8 20 10',
    'M24 18 L30 14 Q32 12 32 10 Q32 8 28 8 Q26 8 28 10',
    // Large open flowers along spike
    'M24 12 L20 10 Q18 8 16 10 Q18 12 20 12 Q22 10 22 10',
    'M24 12 L28 10 Q30 8 32 10 Q30 12 28 12 Q26 10 26 10',
    'M24 16 L20 14 Q18 16 16 18 Q18 20 20 20 Q22 18 22 18',
    'M24 16 L28 14 Q30 16 32 18 Q30 20 28 20 Q26 18 26 18',
    'M24 20 L21 18 Q19 16 18 18 Q19 20 21 20 Q23 18 23 18',
    'M24 20 L27 18 Q29 16 30 18 Q29 20 27 20 Q25 18 25 18',
  ],
  'Hollyhock'
);

// Mint (generic) - square stem, opposite leaves, flower spike
export const MintIllustration = createSvgComponent(
  '0 0 48 48',
  [
    // Square stem
    'M20 42 L20 10',
    'M28 42 L28 10',
    'M20 26 L28 26',
    'M20 18 L28 18',
    // Opposite leaves - bottom
    'M20 40 L12 36',
    'M20 40 L14 32',
    'M28 40 L36 36',
    'M28 40 L34 32',
    // Middle
    'M20 28 L12 26',
    'M20 28 L14 22',
    'M28 28 L36 26',
    'M28 28 L34 22',
    // Upper
    'M20 18 L12 18',
    'M20 18 L14 14',
    'M28 18 L36 18',
    'M28 18 L34 14',
    // Flower spike
    'M24 10 L24 6',
    'M24 10 L21 8',
    'M24 10 L27 8',
    'M21 8 L19 6',
    'M27 8 L29 6',
    'M24 8 L22 6',
    'M24 8 L26 6',
  ],
  'Mint'
);

// Type for our herb illustration components (forwardRef function components)
type HerbIllustrationComponent = React.ForwardRefExoticComponent<
  HerbIllustrationProps & React.RefAttributes<SVGSVGElement>
>;

// Map of herb key to illustration component
export const herbIllustrations: Record<string, HerbIllustrationComponent> = {
  chamomile: ChamomileIllustration,
  lavender: LavenderIllustration,
  peppermint: PeppermintIllustration,
  lemon_balm: LemonBalmIllustration,
  echinacea: EchinaceaIllustration,
  ginger: GingerIllustration,
  thyme: ThymeIllustration,
  yarrow: YarrowIllustration,
  nettle: NettleIllustration,
  hollyhock: HollyhockIllustration,
  mint: MintIllustration,
  mint_generic: MintIllustration,
};

// Default illustration for unknown herbs
export const DefaultHerbIllustration: HerbIllustrationComponent = createSvgComponent(
  '0 0 48 48',
  [
    'M24 42 L24 12',
    'M24 36 L14 32',
    'M24 36 L34 32',
    'M24 26 L12 24',
    'M24 26 L36 24',
    'M24 16 L20 10 Q24 6 28 10 L24 16',
    'M24 16 L18 22 Q16 26 14 28',
    'M24 16 L30 22 Q32 26 34 28',
  ],
  'Default'
);

// Helper to get illustration by herb key
export function getHerbIllustration(key: string): HerbIllustrationComponent {
  return herbIllustrations[key] || DefaultHerbIllustration;
}
