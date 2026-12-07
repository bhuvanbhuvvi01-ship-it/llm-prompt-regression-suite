'use client';

import clsx from 'clsx';
import type { DiffOp, LineDiff } from '@/lib/api';
import { splitSides } from '@/lib/diff';

/** Side-by-side word-level diff: deletions highlighted on the left, insertions on the right. */
export function SideBySideDiff({ ops, leftTitle, rightTitle }: { ops: DiffOp[]; leftTitle: React.ReactNode; rightTitle: React.ReactNode }) {
  const { left, right } = splitSides(ops);
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {[
        { title: leftTitle, segments: left, cls: 'diff-del' },
        { title: rightTitle, segments: right, cls: 'diff-ins' },
      ].map((side, i) => (
        <div key={i} className="min-w-0 rounded-lg border border-border">
          <div className="border-b border-border bg-surface-2 px-3 py-1.5 text-xs font-medium">{side.title}</div>
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words p-3 font-mono text-xs leading-relaxed">
            {side.segments.length === 0 ? <span className="text-muted">(empty)</span> : null}
            {side.segments.map((s, j) => (
              <span key={j} className={clsx(s.changed && side.cls)}>
                {s.text}
              </span>
            ))}
          </pre>
        </div>
      ))}
    </div>
  );
}

/** Unified line diff with intra-line word highlights (prompt version comparison). */
export function LineDiffView({ lines, empty = 'No changes' }: { lines: LineDiff[]; empty?: string }) {
  if (lines.length === 0) return <p className="px-3 py-4 text-xs text-muted">{empty}</p>;
  return (
    <div className="overflow-auto rounded-lg border border-border font-mono text-xs leading-relaxed">
      {lines.map((l, i) => (
        <div
          key={i}
          className={clsx(
            'grid grid-cols-[2.5rem_2.5rem_1rem_1fr]',
            l.op === 'delete' && 'bg-err/[0.06]',
            l.op === 'insert' && 'bg-ok/[0.07]',
          )}
        >
          <span className="select-none px-2 text-right text-muted/70">{l.leftNo ?? ''}</span>
          <span className="select-none px-2 text-right text-muted/70">{l.rightNo ?? ''}</span>
          <span className={clsx('select-none', l.op === 'delete' ? 'text-err' : l.op === 'insert' ? 'text-ok' : 'text-muted/50')}>
            {l.op === 'delete' ? '−' : l.op === 'insert' ? '+' : ' '}
          </span>
          <span className="whitespace-pre-wrap break-words py-px pr-3">
            {l.words
              ? l.words.map((w, j) => (
                  <span key={j} className={clsx(w.op === 'delete' && 'diff-del', w.op === 'insert' && 'diff-ins')}>
                    {w.text}
                  </span>
                ))
              : l.text || ' '}
          </span>
        </div>
      ))}
    </div>
  );
}
