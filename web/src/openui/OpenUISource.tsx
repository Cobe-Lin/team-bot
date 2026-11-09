/**
 * @fileoverview Plain view of an OpenUI block, shown while the chart library
 * loads or when the block cannot be rendered. Kept out of the lazy chunk.
 */

/** The block's code, so its data stays readable. */
export function OpenUISource({source}: {source: string}) {
  return (
    <pre>
      <code>{source}</code>
    </pre>
  );
}
