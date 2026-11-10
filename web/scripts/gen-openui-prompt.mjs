/**
 * @fileoverview Writes the OpenUI Lang guide that bots get in their system
 * prompt (src/team_bot/chats/openui_prompt.md).
 *
 * The guide keeps OpenUI's syntax rules and the signatures of the components
 * left after `REMOVED`, without its notes about forms, bindings and tool
 * calls, which chat replies never use. Rerun after upgrading
 * @openuidev/react-ui:
 *
 *   node scripts/gen-openui-prompt.mjs   (Node 23.6+, for the .ts import)
 */
import {writeFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';

import {REMOVED} from '../src/openui/spec.ts';

const {openuiLibrary} = await import('@openuidev/react-ui/genui-lib');
const full = openuiLibrary
  .extend({components: {remove: REMOVED}})
  .prompt({inlineMode: true, toolCalls: false, bindings: false, builtinFunctions: false});

/** Returns the body of the `## title` section of the generated prompt. */
function section(title) {
  const start = full.indexOf(`## ${title}`);
  if (start < 0) throw new Error(`OpenUI prompt has no "${title}" section`);
  const end = full.indexOf('\n## ', start + 3);
  return full.slice(full.indexOf('\n', start) + 1, end < 0 ? undefined : end).trim();
}

const syntax = section('Syntax Rules');
const signatures = section('Component Signatures')
  .split('\n')
  // Group notes ("- ...") mention removed components, $bindings and @functions.
  .filter((line) => !line.startsWith('- ') && !/ActionExpression`|\$binding/.test(line))
  .join('\n')
  .replace(/; use plucked arrays: [^\n]*/g, '')
  .replace(/\n{3,}/g, '\n\n')
  .replace(/^### /gm, '#### ');

const guide = `Write the block as \`\`\`openui-lang. Each block is a standalone program; all data must be literal values
(numbers you already computed) — there are no variables from tools, no $state and no @functions.

### Syntax Rules

${syntax}

### Component Signatures

${signatures}

### Example

\`\`\`openui-lang
root = Stack([kpis, trend, table])
kpis = OverviewCardBlock([k1, k2])
k1 = OverviewCardItem("users", Text("text", "新增用户"), MetricIndicatorInline("1,204", "较上周", {direction: "up", value: 12}))
k2 = OverviewCardItem("churn", Text("text", "流失率"), MetricIndicatorInline("3.1%", "较上周", {direction: "down", value: 0.4}))
trend = Card([CardHeader("每日新增"), LineChart(["周一", "周二", "周三", "周四", "周五"], [Series("新增", [180, 210, 260, 240, 314])])])
table = Table([Col("渠道", ["自然", "广告", "邀请"]), Col("新增", [620, 410, 174], "number")])
\`\`\`
`;

const out = fileURLToPath(new URL('../../src/team_bot/chats/openui_prompt.md', import.meta.url));
writeFileSync(out, guide);
console.log(`wrote ${out} (${guide.length} chars)`);
