// Render only literal inline code and unambiguous sequential steps. No HTML,
// Markdown interpreter, linkification or executable command actions.
function inline(text: string) {
  if (text.includes('``') || text.split('`').length % 2 === 0) return text;
  return text.split(/(`[^`\n]+`)/g).map((part, index) =>
    index % 2 === 1 ? (
      <code key={index} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-indigo-900">
        {part.slice(1, -1)}
      </code>
    ) : part,
  );
}

function procedure(body: string) {
  // Mask code at equal UTF-16 length so step boundaries never cut commands.
  if (body.includes('``') || body.split('`').length % 2 === 0) return body;
  const plain = body.replace(/`[^`\n]+`/g, token => 'x'.repeat(token.length));
  const markers = [...plain.matchAll(/(?:^|\n|[.!?:。]\s+)(\d{1,2})[.)][ \t]+/g)];
  if (markers.length < 2 || markers.some((m, i) => Number(m[1]) !== i + 1)) {
    return inline(body);
  }
  const starts = markers.map(m => m.index! + m[0].indexOf(m[1]));
  const intro = body.slice(0, starts[0]).trimEnd();
  return (
    <>
      {inline(intro)}
      <ol className="my-2 list-decimal space-y-2 pl-6">
        {starts.map((start, i) => (
          <li key={start}>{inline(body.slice(start, starts[i + 1]).replace(/^\d+[.)][ \t]+/, '').trimEnd())}</li>
        ))}
      </ol>
    </>
  );
}

export function AgentAnswer({ text }: { text: string }) {
  const split = text.search(/\n\n(?=조회 결과의 참고 출처 \(문장별 인용 아님\):|일부 조회 근거만 사용)/);
  const body = split < 0 ? text : text.slice(0, split);
  return (
    <div className="whitespace-pre-wrap leading-7 [overflow-wrap:anywhere]">
      {procedure(body)}
      {split >= 0 && text.slice(split)}
    </div>
  );
}
