/**
 * Design System Spacing Tokens
 * 
 * All spacing in the application should use these tokens to ensure consistency.
 * Based on a 4px base unit (0.25rem).
 */

export const spacing = {
  // Base unit: 4px = 0.25rem
  0: "0",
  1: "0.25rem",  // 4px
  2: "0.5rem",   // 8px
  3: "0.75rem",  // 12px
  4: "1rem",     // 16px
  5: "1.25rem",  // 20px
  6: "1.5rem",   // 24px
  8: "2rem",     // 32px
  10: "2.5rem",  // 40px
  12: "3rem",    // 48px
  16: "4rem",    // 64px
  20: "5rem",    // 80px
  24: "6rem",    // 96px
} as const;

// Semantic spacing aliases for common use cases
export const semanticSpacing = {
  // Component internal spacing
  xs: spacing[1],    // 4px - tight internal spacing
  sm: spacing[2],    // 8px - standard internal spacing
  md: spacing[3],    // 12px - comfortable internal spacing
  lg: spacing[4],    // 16px - generous internal spacing
  xl: spacing[6],    // 24px - section internal spacing
  
  // Layout spacing
  gapXs: spacing[1],  // 4px - tight gaps
  gapSm: spacing[2],  // 8px - standard gaps
  gapMd: spacing[3],  // 12px - comfortable gaps
  gapLg: spacing[4],  // 16px - generous gaps
  gapXl: spacing[6],  // 24px - section gaps
  
  // Container padding
  paddingXs: spacing[2],  // 8px - card/content padding
  paddingSm: spacing[3],  // 12px - standard card padding
  paddingMd: spacing[4],  // 16px - generous card padding
  paddingLg: spacing[6],  // 24px - section padding
  paddingXl: spacing[8],  // 32px - page padding
  
  // Margin
  marginXs: spacing[1],   // 4px - tight margins
  marginSm: spacing[2],   // 8px - standard margins
  marginMd: spacing[3],   // 12px - comfortable margins
  marginLg: spacing[4],   // 16px - generous margins
  marginXl: spacing[6],   // 24px - section margins
  
  // Page/Container
  pagePadding: spacing[4],    // 16px - mobile page padding
  pagePaddingMd: spacing[6],  // 24px - desktop page padding
  pagePaddingLg: spacing[8],  // 32px - wide page padding
  
  // Section spacing
  sectionGap: spacing[6],     // 24px - between sections
  sectionGapLg: spacing[8],   // 32px - major sections
} as const;

// CSS variable names for runtime usage
export const cssVariables = {
  "--space-0": spacing[0],
  "--space-1": spacing[1],
  "--space-2": spacing[2],
  "--space-3": spacing[3],
  "--space-4": spacing[4],
  "--space-5": spacing[5],
  "--space-6": spacing[6],
  "--space-8": spacing[8],
  "--space-10": spacing[10],
  "--space-12": spacing[12],
  "--space-16": spacing[16],
  "--space-20": spacing[20],
  "--space-24": spacing[24],
} as const;

export type SpacingToken = keyof typeof spacing;
export type SemanticSpacingToken = keyof typeof semanticSpacing;
