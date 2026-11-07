/**
 * @fileoverview The product's geometric brand mark.
 */

/** Geometric brand mark: three teammates and one bot. Follows the text color. */
export function BrandMark({size = 24, className = ''}: {size?: number; className?: string}) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className={className}>
      <circle cx="7" cy="7" r="4.5" />
      <circle cx="17" cy="7" r="4.5" />
      <circle cx="7" cy="17" r="4.5" />
      <rect x="12.5" y="12.5" width="9" height="9" rx="2.5" />
    </svg>
  );
}
