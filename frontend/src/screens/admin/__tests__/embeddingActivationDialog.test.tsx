import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import EmbeddingActivationDialog from '../EmbeddingActivationDialog';
import { setCachedCsrfTokenForTests } from '../../../api/csrf';
import type { EmbeddingProfileDto } from '../../../api/types';

const profile: EmbeddingProfileDto = {
  id: 'emb-id', code: 'emb-synthetic', name: 'Synthetic Embedding', provider: 'OPENAI_COMPATIBLE',
  model: 'synthetic-embedding', base_url: 'https://gateway.test/v1', credential_secret_id: null,
  request_timeout_ms: null, status: null, lock_version: 5, created_at: '', updated_at: '',
  dimension: 1024, distance_metric: 'cosine', is_active_for_tools: false,
};
const activated = { ...profile, is_active_for_tools: true, lock_version: 6 };
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}
function setup(response: Response | Promise<Response>, target = profile) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal('fetch', fetchMock);
  setCachedCsrfTokenForTests('csrf-test');
  const close = vi.fn();
  const view = render(<EmbeddingActivationDialog profile={target} onClose={close} />);
  return { fetchMock, close, view };
}
function executeButton() { return screen.getByRole('button', { name: '검색용 활성화 실행' }); }
function typeCode(code: string) { fireEvent.change(screen.getByLabelText('대상 프로필 코드 확인 입력'), { target: { value: code } }); }
function confirm() { fireEvent.click(screen.getByRole('checkbox')); }
function start() { confirm(); typeCode(profile.code); fireEvent.click(executeButton()); }

describe('Tool-search embedding activation', () => {
  afterEach(() => { vi.unstubAllGlobals(); setCachedCsrfTokenForTests(null); });

  it('requires both explicit confirmation and exact code and cancels without a mutation', () => {
    const { fetchMock, close } = setup(json(activated));
    expect(executeButton()).toBeDisabled();
    typeCode(profile.code);
    expect(executeButton()).toBeDisabled();
    typeCode('different-code'); confirm();
    expect(executeButton()).toBeDisabled();
    typeCode(profile.code);
    expect(executeButton()).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(close).toHaveBeenCalledWith(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    { ...profile, is_active_for_tools: true },
    { ...profile, lock_version: 0 },
  ])('does not allow already active or invalid-version profile: $lock_version', target => {
    const { fetchMock } = setup(json(activated), target);
    expect(screen.getByRole('checkbox')).toBeDisabled();
    expect(executeButton()).toBeDisabled();
    fireEvent.click(executeButton());
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends exact activation POST with version and CSRF, not a patch or probe', async () => {
    const { fetchMock, close } = setup(json(activated));
    start();
    expect(await screen.findByText(/서버가 검색용 활성화 변경을 반환했습니다/)).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/model-profiles/embeddings/emb-id/activate-for-tools');
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('If-Match')).toBe('5');
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-test');
    expect(init.body).toBeUndefined();
    expect(executeButton()).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(close).toHaveBeenCalledWith(true);
  });

  it.each([
    { body: { error: { code: 'RESOURCE_VERSION_CONFLICT', message: 'private-raw' } }, status: 409, message: /프로필 버전 또는 활성화 상태가 충돌했습니다/ },
    { body: { error: { code: 'RESOURCE_CONFLICT', message: 'private-raw' } }, status: 409, message: /프로필 버전 또는 활성화 상태가 충돌했습니다/ },
    { body: { error: { code: 'FORBIDDEN', message: 'private-raw' } }, status: 403, message: /권한, 로그인 또는 프로필 상태가 변경되었습니다/ },
    { body: { ...activated, id: 'different-profile' }, status: 200, message: /활성화 결과를 확정할 수 없습니다/ },
    { body: { ...activated, is_active_for_tools: false }, status: 200, message: /활성화 결과를 확정할 수 없습니다/ },
    { body: { ...activated, lock_version: 5 }, status: 200, message: /활성화 결과를 확정할 수 없습니다/ },
  ])('blocks retry and requires refresh on conflict or inconsistent response: $status', async ({ body, status, message }) => {
    const { fetchMock, close } = setup(json(body, status));
    start();
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText(/서버가 검색용 활성화 변경을 반환했습니다/)).not.toBeInTheDocument();
    expect(screen.queryByText('private-raw')).not.toBeInTheDocument();
    expect(executeButton()).toBeDisabled();
    fireEvent.click(executeButton());
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(close).toHaveBeenCalledWith(true);
  });

  it('does not resend an uncertain network result', async () => {
    const { fetchMock, close } = setup(json(activated));
    fetchMock.mockRejectedValueOnce(new Error('lost response'));
    start();
    expect(await screen.findByText(/활성화 결과를 확정할 수 없습니다/)).toBeInTheDocument();
    expect(executeButton()).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(close).toHaveBeenCalledWith(true);
  });

  it('prevents duplicate activation and closing while pending', async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>(r => { resolve = r; });
    const { fetchMock, close } = setup(pending);
    start();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.click(executeButton());
    expect(screen.getByRole('button', { name: '닫고 최신 조회' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(close).not.toHaveBeenCalled();
    resolve(json(activated));
    expect(await screen.findByText(/서버가 검색용 활성화 변경을 반환했습니다/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
