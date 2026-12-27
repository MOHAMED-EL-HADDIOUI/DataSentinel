'use client';

import CodeMirror from '@uiw/react-codemirror';
import { yaml } from '@codemirror/lang-yaml';
import { Check, Copy } from 'lucide-react';
import * as React from 'react';

export function YamlEditor({
  value,
  onChange,
  height = '520px',
  readOnly = false,
  ariaLabel = 'Contract YAML editor',
}: {
  value: string;
  onChange?: (value: string) => void;
  height?: string;
  readOnly?: boolean;
  ariaLabel?: string;
}) {
  return (
    <div
      className="overflow-hidden rounded-xl border border-line-strong bg-paper text-[13px] shadow-inner focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/20"
      aria-label={ariaLabel}
    >
      <CodeMirror
        value={value}
        height={height}
        theme="light"
        readOnly={readOnly}
        extensions={[yaml()]}
        onChange={onChange}
        basicSetup={{
          lineNumbers: true,
          foldGutter: false,
          highlightActiveLine: !readOnly,
          highlightActiveLineGutter: !readOnly,
          autocompletion: false,
          bracketMatching: true,
          indentOnInput: true,
        }}
        style={{ fontSize: 13, fontFamily: 'var(--font-geist-mono)' }}
      />
    </div>
  );
}

export function YamlBlock({ code, maxHeight = '520px' }: { code: string; maxHeight?: string }) {
  const [copied, setCopied] = React.useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }
  return (
    <div className="relative overflow-hidden rounded-xl border border-line bg-[#101a19]">
      <button
        type="button"
        onClick={copy}
        className="absolute right-2.5 top-2.5 inline-flex items-center gap-1.5 rounded-md border border-sidebar-line bg-sidebar-raised px-2 py-1 text-[11px] font-medium text-sidebar-ink transition-colors hover:bg-sidebar-line"
      >
        {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
        {copied ? 'Copied' : 'Copy'}
      </button>
      <pre
        className={`scrollbar-thin overflow-auto p-4 pr-20 font-mono text-[12px] leading-relaxed text-[#d7e5e2]`}
        style={{ maxHeight }}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}
