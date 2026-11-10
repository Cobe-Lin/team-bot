/**
 * @fileoverview The product's brand mark, tinted with the current text color.
 */

/** Bot-face speech bubble mark. Follows the text color via a CSS mask. */
export function BrandMark({size = 24, className = ''}: {size?: number; className?: string}) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block shrink-0 bg-current ${className}`}
      style={{
        width: size,
        height: size,
        maskImage: 'url(/logo-mark.png)',
        WebkitMaskImage: 'url(/logo-mark.png)',
        maskSize: 'contain',
        WebkitMaskSize: 'contain',
        maskRepeat: 'no-repeat',
        WebkitMaskRepeat: 'no-repeat',
        maskPosition: 'center',
        WebkitMaskPosition: 'center',
      }}
    />
  );
}
