import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ModelProfileFormDialog from '../ModelProfileFormDialog';
import { setCachedCsrfTokenForTests } from '../../../api/csrf';
import type { LLMProfileDto } from '../../../api/types';

const llm: LLMProfileDto = {
  id: 'llm-id', code: 'llm-code', name: 'LLM', provider: 'OPENAI_COMPATIBLE',
  model: 'chat', base_url: 'https://gateway.test/v1', credential_secret_id: null,
  request_timeout_ms: null, parameters: null, status: null, lock_version: 5, created_at: '', updated_at: '',
};
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}
function confirm() { fireEvent.click(screen.getByRole('checkbox')); }
function save() { fireEvent.click(screen.getByRole('button', { name: '저장' })); }
function rename() { fireEvent.change(screen.getByLabelText('이름'), { target: { value: 'Renamed' } }); }

describe('model profile dialog mutations', () => {
  afterEach(() => { vi.unstubAllGlobals(); setCachedCsrfTokenForTests(null); });

  it('requires explicit confirmation, sends changed fields with If-Match, and displays server result', async () => {
    const onSaved = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue(json({ ...llm, name: 'Renamed', lock_version: 6 }));
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    render(<ModelProfileFormDialog kind="llm" profile={llm} onClose={vi.fn()} onSaved={onSaved} />);
    rename();
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
    confirm();
    save();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ lock_version: 6 })));
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/model-profiles/llm/llm-id');
    expect(init.method).toBe('PATCH');
    expect(new Headers(init.headers).get('If-Match')).toBe('5');
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-test');
    expect(JSON.parse(String(init.body))).toEqual({ name: 'Renamed' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not mutate when cancelled', () => {
    const close = vi.fn();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<ModelProfileFormDialog kind="llm" profile={llm} onClose={close} onSaved={vi.fn()} />);
    rename();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(close).toHaveBeenCalledWith(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('requires reload rather than retry after stale version', async () => {
    const close = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue(json({ error: { code: 'RESOURCE_VERSION_CONFLICT', message: 'stale' } }, 409));
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    render(<ModelProfileFormDialog kind="llm" profile={llm} onClose={close} onSaved={vi.fn()} />);
    rename(); confirm(); save();
    expect(await screen.findByText(/다른 변경 사항이 먼저 저장되었습니다/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(close).toHaveBeenCalledWith(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('creates an inactive-by-contract embedding profile via POST only', async () => {
    const onSaved = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue(json({ ...llm, dimension: 1024, distance_metric: 'cosine', is_active_for_tools: false }, 201));
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    render(<ModelProfileFormDialog kind="embedding" onClose={vi.fn()} onSaved={onSaved} />);
    fireEvent.change(screen.getByLabelText('이름'), { target: { value: 'Emb' } });
    fireEvent.change(screen.getByLabelText('모델명'), { target: { value: 'embed' } });
    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: 'https://gateway.test/v1' } });
    fireEvent.change(screen.getByLabelText('차원'), { target: { value: '1024' } });
    confirm(); save();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ is_active_for_tools: false })));
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/model-profiles/embeddings');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toMatchObject({ dimension: 1024, distance_metric: 'cosine' });
    expect(JSON.parse(String(init.body))).not.toHaveProperty('is_active_for_tools');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([
    { kind: 'llm' as const, name: '', url: 'https://gateway.test/v1', timeout: '', dimension: '', message: '이름은 1~255자로 입력하세요.' },
    { kind: 'llm' as const, name: 'Synthetic', url: 'invalid-url', timeout: '', dimension: '', message: 'Base URL은 인증정보·쿼리·fragment 없는 HTTP(S) 주소로 입력하세요.' },
    { kind: 'llm' as const, name: 'Synthetic', url: 'https://example.invalid/v1', timeout: '-1', dimension: '', message: '요청 제한 시간은 1000~300000 ms의 정수로 입력하세요.' },
    { kind: 'embedding' as const, name: 'Synthetic', url: 'https://example.invalid/v1', timeout: '', dimension: '-1', message: '차원은 양의 정수로 입력하세요.' },
  ])('rejects invalid $kind input before any fetch: $message', async ({ kind, name, url, timeout, dimension, message }) => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('No network allowed'));
    const onSaved = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    render(<ModelProfileFormDialog kind={kind} onClose={vi.fn()} onSaved={onSaved} />);
    fireEvent.change(screen.getByLabelText('이름'), { target: { value: name } });
    fireEvent.change(screen.getByLabelText('모델명'), { target: { value: 'synthetic-model' } });
    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: url } });
    fireEvent.change(screen.getByLabelText('요청 제한 시간 (ms)'), { target: { value: timeout } });
    if (kind === 'embedding') fireEvent.change(screen.getByLabelText('차원'), { target: { value: dimension } });
    confirm(); save();
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('blocks repeated save when the result of a write is uncertain', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('lost response'));
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    render(<ModelProfileFormDialog kind="llm" profile={llm} onClose={vi.fn()} onSaved={vi.fn()} />);
    rename(); confirm(); save();
    expect(await screen.findByText(/저장 결과를 확정할 수 없습니다/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
