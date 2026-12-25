// Windows can reserve a whole block of consecutive ports for virtual networking.
// Keep the original range compatible and spread alternatives across blocks.
export const FRAME_PORTS = [...Array.from({ length: 10 }, (_, i) => 8790 + i), 18790, 28790, 38790];
