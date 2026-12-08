import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import ModelProfiles from '../ModelProfiles';
import ModelProfileDetail from '../ModelProfileDetail';
import { setCachedCsrfTokenForTests } from '../../../api/csrf';

const common = {
  id: 'synthetic-llm', code: 'llm-test', name: 'Actual LLM', provider: 'OPENAI_COMPATIBLE',
  model: 'local-chat-test', base_url: 'https://gateway.test/v1', credential_secret_id: null,
  request_timeout_ms: null, status: null, created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z', lock_version: 1,
};
const llm = { ...common, parameters: null };
const embedding = { ...common, id: 'synthetic-embedding', name: 'Actual Embedding',
  model: 'local-embedding-test', dimension: 1024, distance_metric: 'cosine',
  is_active_for_tools: true, credential_secret_id: 'secret-reference-not-for-display' };
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}
function page(items: unknown[]) {
  return { items, page: 1, page_size: 20, total: items.length, has_next: false };
}
function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/admin/model-profiles" element={<ModelProfiles />} />
    <Route path="/admin/model-profiles/:profileId" element={<ModelProfileDetail />} />
  </Routes></MemoryRouter>);
}
const root = '/api/v1/model-profiles';
function stub() {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    expect(init?.method).toBe('GET');
    const path = url.split('?')[0];
    if (path === root + '/llm') return json(page([llm]));
    if (path === root + '/embeddings') return json(page([embedding]));
    if (path === root + '/llm/' + llm.id) return json(llm);
    if (path === root + '/embeddings/' + embedding.id) return json(embedding);
    return json({ error: { code: 'NOT_FOUND', message: 'missing' } }, 404);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('Live model profile read-only UI', () => {
  afterEach(() => { vi.unstubAllGlobals(); setCachedCsrfTokenForTests(null); });

  it('shows exact API rows in both tabs and opens the matching detail without mutation', async () => {
    const fetchMock = stub();
    renderAt('/admin/model-profiles');
    expect(await screen.findByRole('link', { name: llm.name })).toBeInTheDocument();
    expect(screen.getByText(llm.model)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Embedding Profiles' }));
    expect(await screen.findByRole('link', { name: embedding.name })).toBeInTheDocument();
    expect(screen.queryByText(llm.name)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: embedding.name }));
    expect(await screen.findByRole('heading', { name: embedding.name })).toBeInTheDocument();
    expect(screen.getByText('1024')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tool 검색용 활성화' })).not.toBeInTheDocument();
    expect(screen.getByText(/재활성화 및 주요 검색 설정 변경은 제공하지 않습니다/)).toBeInTheDocument();
    expect(screen.queryByText(embedding.credential_secret_id)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '연결 테스트' })).toBeInTheDocument();
    expect(screen.queryByText('연결 테스트 성공: Embedding 응답 및 차원 확인.')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.map(c => c[0].split('?')[0])).toEqual([
      root + '/llm', root + '/embeddings', root + '/embeddings/' + embedding.id,
    ]);
  });

  it('opens the correct create and edit dialogs without writes; protects active embedding fields', async () => {
    const fetchMock = stub();
    renderAt('/admin/model-profiles?type=embedding');
    expect(await screen.findByRole('link', { name: embedding.name })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '새 프로필' }));
    expect(screen.getByRole('heading', { name: 'Embedding 프로필 등록' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '저장' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    fireEvent.click(screen.getByRole('link', { name: embedding.name }));
    expect(await screen.findByRole('heading', { name: embedding.name })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '편집' }));
    expect(screen.getByRole('heading', { name: 'Embedding 프로필 수정' })).toBeInTheDocument();
    expect(screen.getByLabelText('모델명')).toBeDisabled();
    expect(screen.getByLabelText('차원')).toBeDisabled();
    expect(screen.getByLabelText('Base URL')).toBeDisabled();
    expect(screen.getByLabelText('이름')).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(fetchMock.mock.calls.map(c => c[0].split('?')[0])).toEqual([
      root + '/embeddings', root + '/embeddings/' + embedding.id,
    ]);
  });

  it('opens the connection dialog for the exact saved profile and cancels without a probe', async () => {
    const fetchMock = stub();
    renderAt('/admin/model-profiles/' + llm.id + '?type=llm');
    expect(await screen.findByRole('heading', { name: llm.name })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tool 검색용 활성화' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '연결 테스트' }));
    expect(screen.getByRole('heading', { name: '모델 연결 테스트' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '테스트 실행' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '편집' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(screen.queryByRole('heading', { name: '모델 연결 테스트' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '편집' })).toBeEnabled();
    expect(fetchMock.mock.calls.map(c => c[0])).toEqual([root + '/llm/' + llm.id]);
  });

  it('offers activation only for an inactive embedding and cancels without mutation', async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ ...embedding, is_active_for_tools: false }));
    vi.stubGlobal('fetch', fetchMock);
    renderAt('/admin/model-profiles/' + embedding.id + '?type=embedding');
    expect(await screen.findByRole('heading', { name: embedding.name })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Tool 검색용 활성화' }));
    expect(screen.getByRole('heading', { name: 'Tool 검색용 Embedding 활성화' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '검색용 활성화 실행' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '편집' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '연결 테스트' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '취소' }));
    expect(screen.getByRole('button', { name: '편집' })).toBeEnabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('reloads the actual server state after activation instead of assuming it from the mutation response', async () => {
    const inactive = { ...embedding, is_active_for_tools: false };
    const activated = { ...embedding, lock_version: 2 };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(inactive))
      .mockResolvedValueOnce(json(activated))
      .mockResolvedValueOnce(json(activated));
    vi.stubGlobal('fetch', fetchMock);
    setCachedCsrfTokenForTests('csrf-test');
    renderAt('/admin/model-profiles/' + embedding.id + '?type=embedding');
    expect(await screen.findByRole('heading', { name: embedding.name })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Tool 검색용 활성화' }));
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.change(screen.getByLabelText('대상 프로필 코드 확인 입력'), { target: { value: embedding.code } });
    fireEvent.click(screen.getByRole('button', { name: '검색용 활성화 실행' }));
    expect(await screen.findByText(/서버가 검색용 활성화 변경을 반환했습니다/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '닫고 최신 조회' }));
    expect(await screen.findByText(/재활성화 및 주요 검색 설정 변경은 제공하지 않습니다/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tool 검색용 활성화' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.map(c => [c[0], c[1]?.method])).toEqual([
      [root + '/embeddings/' + embedding.id, 'GET'],
      [root + '/embeddings/' + embedding.id + '/activate-for-tools', 'POST'],
      [root + '/embeddings/' + embedding.id, 'GET'],
    ]);
  });

  it('supports an existing untyped embedding detail URL using only NOT_FOUND fallback', async () => {
    const fetchMock = stub();
    renderAt('/admin/model-profiles/' + embedding.id);
    expect(await screen.findByRole('heading', { name: embedding.name })).toBeInTheDocument();
    expect(fetchMock.mock.calls.map(c => c[0])).toEqual([
      root + '/llm/' + embedding.id, root + '/embeddings/' + embedding.id,
    ]);
  });

  it('never substitutes a different profile for a missing ID', async () => {
    stub();
    renderAt('/admin/model-profiles/missing?type=llm');
    expect(await screen.findByText('모델 프로필을 찾을 수 없습니다.')).toBeInTheDocument();
    expect(screen.queryByText(llm.name)).not.toBeInTheDocument();
  });

  it('does not fallback after forbidden detail', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(json({ error: { code: 'FORBIDDEN', message: 'denied' } }, 403)));
    vi.stubGlobal('fetch', fetchMock);
    renderAt('/admin/model-profiles/denied');
    expect(await screen.findByText('접근 권한이 없습니다')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('distinguishes load failure from empty result and retries', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ error: { code: 'HTTP', message: 'failed' } }, 500))
      .mockResolvedValueOnce(json(page([])));
    vi.stubGlobal('fetch', fetchMock);
    renderAt('/admin/model-profiles');
    expect(await screen.findByText('데이터를 불러오지 못했습니다')).toBeInTheDocument();
    expect(screen.queryByText('등록된 모델 프로필이 없습니다.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
    expect(await screen.findByText('등록된 모델 프로필이 없습니다.')).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });
});
