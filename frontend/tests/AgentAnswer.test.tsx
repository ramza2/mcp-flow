import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { AgentAnswer } from '../src/screens/work/AgentAnswer';

it('renders sequential steps without splitting code, decimals or source rows', () => {
  const footer = '\n\n조회 결과의 참고 출처 (문장별 인용 아님):\n- Guide\n  https://docs.example.org/setup';
  const { container } = render(
    <AgentAnswer text={'버전 2.4: 1. `alpha --name "x. 2. y"` 실행. 2. 확인.' + footer} />,
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(container.querySelector('code')?.textContent).toBe('alpha --name "x. 2. y"');
  expect(container.textContent?.endsWith(footer)).toBe(true);
  expect(container.querySelector('a')).toBeNull();
});

it('supports multiline instructions and keeps markup inert', () => {
  const { container } = render(
    <AgentAnswer text={'1) `pkg add <name>`\n2) <img src=x> [open](javascript:alert(1))'} />,
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(container.querySelector('code')?.textContent).toBe('pkg add <name>');
  expect(container.querySelector('img,a,script,button')).toBeNull();
});

it.each(['1. first. 3. third', '버전 1.2.3', '열린 `표시', '```raw```'])(
  'preserves ambiguous literal text %s', text => {
    const { container } = render(<AgentAnswer text={text} />);
    expect(container.textContent).toBe(text);
    expect(container.querySelector('ol,code')).toBeNull();
  },
);

it('keeps a separate introduction, numbered paragraphs and the source section apart', () => {
  const { container } = render(
    <AgentAnswer text={'안내입니다.\n\n1. `tool init`\n\n2. 완료\n\n조회 결과의 참고 출처 (문장별 인용 아님):\n- Guide'} />,
  );
  expect(screen.getAllByRole('listitem')[1].textContent).toBe('완료');
  expect(container.querySelector('code')?.textContent).toBe('tool init');
});
