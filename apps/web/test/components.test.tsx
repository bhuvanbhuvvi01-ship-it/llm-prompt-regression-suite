import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { BarRows, LineChart, PassBar } from '@/components/charts';
import { LineDiffView, SideBySideDiff } from '@/components/diff-view';
import { Delta, GateBadge, StatusBadge } from '@/components/ui';

describe('diff views', () => {
  it('highlights deletions on the left and insertions on the right', () => {
    const html = renderToStaticMarkup(
      <SideBySideDiff
        ops={[
          { op: 'equal', text: 'label: ' },
          { op: 'delete', text: 'billing' },
          { op: 'insert', text: 'other' },
        ]}
        leftTitle="classifier-v1"
        rightTitle="classifier-v2"
      />,
    );
    expect(html).toContain('<span class="diff-del">billing</span>');
    expect(html).toContain('<span class="diff-ins">other</span>');
    expect(html.indexOf('classifier-v1')).toBeLessThan(html.indexOf('classifier-v2'));
  });

  it('renders line numbers, markers and intra-line highlights', () => {
    const html = renderToStaticMarkup(
      <LineDiffView
        lines={[
          { op: 'delete', text: 'Labels: a, b', leftNo: 1, rightNo: null, words: [{ op: 'equal', text: 'Labels: a' }, { op: 'delete', text: ', b' }] },
          { op: 'insert', text: 'Labels: a', leftNo: null, rightNo: 1, words: null },
          { op: 'equal', text: 'Same', leftNo: 2, rightNo: 2, words: null },
        ]}
      />,
    );
    expect(html).toContain('−');
    expect(html).toContain('+');
    expect(html).toContain('<span class="diff-del">, b</span>');
    expect(renderToStaticMarkup(<LineDiffView lines={[]} empty="Nothing" />)).toContain('Nothing');
  });
});

describe('charts and badges', () => {
  it('draws one path per series and rings flagged points', () => {
    const html = renderToStaticMarkup(
      <LineChart
        ariaLabel="Pass rate"
        format={(v) => `${Math.round(v * 100)}%`}
        max={1}
        points={[{ label: 'Dec 1' }, { label: 'Dec 2', flagged: true }, { label: 'Dec 3' }]}
        series={[
          { name: 'v1', color: 'var(--c1)', values: [0.9, null, 0.92] },
          { name: 'v2', color: 'var(--c2)', values: [null, 0.77, null] },
        ]}
      />,
    );
    expect(html.match(/<path /g)).toHaveLength(2);
    expect(html).toContain('stroke="var(--err)"');
    expect(html).toContain('aria-label="Pass rate"');
    expect(renderToStaticMarkup(<LineChart ariaLabel="x" format={String} points={[]} series={[]} />)).toContain('No completed runs yet');
  });

  it('scales bars to the max value and splits pass bars', () => {
    const html = renderToStaticMarkup(
      <BarRows ariaLabel="cost" format={String} rows={[{ label: 'a', value: 2, color: 'red' }, { label: 'b', value: 1, color: 'blue' }]} />,
    );
    expect(html).toContain('width:100%');
    expect(html).toContain('width:50%');
    expect(renderToStaticMarkup(<PassBar passed={3} failed={1} errors={0} />)).toContain('width:75%');
  });

  it('renders status, gate and delta badges', () => {
    expect(renderToStaticMarkup(<StatusBadge status="failed" />)).toContain('text-err');
    expect(renderToStaticMarkup(<GateBadge passed={false} />)).toContain('gate failed');
    expect(renderToStaticMarkup(<GateBadge passed={null} />)).toContain('—');
    expect(renderToStaticMarkup(<Delta value={{ text: '+5%', tone: 'ok' }} />)).toContain('text-ok');
  });
});
