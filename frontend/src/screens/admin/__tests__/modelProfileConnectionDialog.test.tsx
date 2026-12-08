import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ModelProfileConnectionDialog from '../ModelProfileConnectionDialog';
import { setCachedCsrfTokenForTests } from '../../../api/csrf';
import type { LLMProfileDto, EmbeddingProfileDto } from '../../../api/types';

const llm: LLMProfileDto = {
  id: 'llm-id', code: 'llm-code', name: 'Synthetic LLM', provider: 'OPENAI_COMPATIBLE',
  model: 'synthetic-chat', base_url: 'https://gateway.test/v1', credential_secret_id: null,
  request_timeout_ms: null, parameters: null, status: null, lock_version: 5, created_at: '', updated_at: '',
};
const { parameters: _parameters, ...common } = llm;
const emb: EmbeddingProfileDto = {
  ...common, id: 'emb-id', name: 'Synthetic Embedding', model: 'synthetic-embedding',
  dimension: 1024, distance_metric: 'cosine', is_active_for_tools: true,
};
const result = { success: true, latency_ms: 123, provider: llm.provider, model: llm.model,
  checked_at: '2026-12-08T00:00:00Z', error_code: null, error_message: null };
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}
function setup(response: Response | Promise<Response>, profile: LLMProfileDto | EmbeddingProfileDto = llm) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal('fetch', fetchMock);
  setCachedCsrfTokenForTests('csrf-test');
  const close = vi.fn();
  const view = render(<ModelProfileConnectionDialog profile={profile} onClose={close} />);
  return { fetchMock, close, view };
}
function start() {
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: '테스트 실행' }));
}

describe('explicit provider connection probe', () => {
  afterEach(() => { vi.unstubAllGlobals(); setCachedCsrfTokenForTests(null); });

  it('does not probe before confirmation or on cancel', () => {
    const { fetchMock, close } = setup(json(result));
    expect(screen.getByRole('button', { name: '테스트 실행' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '테스트 실행' }));
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(close).toHaveBeenCalledOnce();
  });

  it('performs only the LLM probe POST with session CSRF and presents actual success', async () => {
    const { fetchMock } = setup(json(result));
    start();
    expect(await screen.findByText('연결 테스트 성공: 모델 목록에서 등록 모델 확인.')).toBeInTheDocument();
    expect(screen.getByText('123 ms')).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/model-profiles/llm/llm-id/connection-tests');
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-test');
    expect(init.body).toBeUndefined();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: '테스트 실행' })).toBeDisabled();
  });

  it('distinguishes HTTP 200 embedding failure from success and suppresses raw diagnostics', async () => {
    const { fetchMock } = setup(json({ ...result, model: emb.model, success: false,
      error_code: 'DIMENSION_MISMATCH', error_message: 'sensitive-raw-diagnostic' }), emb);
    start();
    expect(await screen.findByText(/연결 테스트 실패: 반환된 Embedding 차원/)).toBeInTheDocument();
    expect(screen.getByText('DIMENSION_MISMATCH')).toBeInTheDocument();
    expect(screen.queryByText('sensitive-raw-diagnostic')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/model-profiles/embeddings/emb-id/connection-tests');
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('shows embedding success without activating the profile', async () => {
    const { fetchMock } = setup(json({ ...result, model: emb.model }), emb);
    start();
    expect(await screen.findByText('연결 테스트 성공: Embedding 응답 및 차원 확인.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it.each([
    { body: { error: { code: 'FORBIDDEN', message: 'private-raw' } }, status: 403, message: '연결 테스트 권한 또는 로그인 상태를 확인하세요.' },
    { body: { error: { code: 'HTTP', message: 'private-raw' } }, status: 502, message: '연결 테스트 요청의 결과를 확인하지 못했습니다. 자동으로 재실행하지 않습니다.' },
    { body: { ...result, success: 'true' }, status: 200, message: '연결 테스트 응답을 확인할 수 없습니다. 성공 여부를 확정하지 않습니다.' },
    { body: { ...result, model: 'different-model' }, status: 200, message: '조회한 프로필과 테스트 응답의 모델 정보가 다릅니다. 최신 프로필을 확인하세요.' },
  ])('does not claim success for invalid or failed response: $message', async ({ body, status, message }) => {
    const { fetchMock } = setup(json(body, status));
    start();
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText(/연결 테스트 성공:/)).not.toBeInTheDocument();
    expect(screen.queryByText('private-raw')).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: '테스트 실행' })).toBeDisabled();
  });

  it('prevents duplicate execution while a probe is pending', async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>(r => { resolve = r; });
    const { fetchMock, close } = setup(pending);
    start();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByRole('button', { name: '테스트 실행' }));
    expect(screen.getByRole('button', { name: '닫기' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '닫기' }));
    expect(close).not.toHaveBeenCalled();
    resolve(json(result));
    expect(await screen.findByText('연결 테스트 성공: 모델 목록에서 등록 모델 확인.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});
