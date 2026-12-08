import { describe, expect, it } from 'vitest';
import { buildProfileSave, initialProfileForm } from '../modelProfileForm';
import type { LLMProfileDto, EmbeddingProfileDto } from '../../../api/types';

const llm: LLMProfileDto = {
  id: 'llm-id', code: 'llm-code', name: 'LLM', provider: 'OPENAI_COMPATIBLE',
  model: 'chat', base_url: 'https://gateway.test/v1', credential_secret_id: '11111111-1111-4111-8111-111111111111',
  request_timeout_ms: 5000, parameters: { temperature: 0.2 }, status: null,
  lock_version: 5, created_at: '', updated_at: '',
};
const { parameters: _parameters, ...common } = llm;
const embedding: EmbeddingProfileDto = {
  ...common, dimension: 1024, distance_metric: 'cosine', is_active_for_tools: true,
};

describe('model profile write form', () => {
  it('builds new LLM fields without secrets or implicit advanced parameters', () => {
    const result = buildProfileSave('llm', { ...initialProfileForm(), name: ' New ', model: 'chat', base_url: 'https://gateway.test/v1' });
    expect(result).toEqual({ kind: 'llm', mode: 'create', body: {
      name: 'New', provider: 'OPENAI_COMPATIBLE', model: 'chat', base_url: 'https://gateway.test/v1',
      request_timeout_ms: null, credential_secret_id: null,
    } });
  });
  it('creates embedding without activation flags', () => {
    const result = buildProfileSave('embedding', { ...initialProfileForm(), name: 'Emb', model: 'embed', base_url: 'https://gateway.test/v1', dimension: '1024' });
    expect(result.body).toMatchObject({ dimension: 1024, distance_metric: 'cosine' });
    expect(result.body).not.toHaveProperty('is_active_for_tools');
  });
  it('sends only changed fields and preserves existing credentials/parameters', () => {
    expect(buildProfileSave('llm', { ...initialProfileForm(llm), name: 'Renamed', timeout: '' }, llm))
      .toEqual({ kind: 'llm', mode: 'update', body: { name: 'Renamed', request_timeout_ms: null } });
  });
  it('rejects no-op, invalid timeout and credential-bearing URL', () => {
    expect(() => buildProfileSave('llm', initialProfileForm(llm), llm)).toThrow('변경된 내용');
    expect(() => buildProfileSave('llm', { ...initialProfileForm(llm), timeout: '999' }, llm)).toThrow('1000');
    expect(() => buildProfileSave('llm', { ...initialProfileForm(llm), base_url: 'https://user:pass@gateway.test/v1' }, llm)).toThrow('Base URL');
  });
  it('requires explicit credential choice for destination changes', () => {
    const form = { ...initialProfileForm(llm), base_url: 'https://other.test/v1' };
    expect(() => buildProfileSave('llm', form, llm)).toThrow('Secret 참조');
    expect(buildProfileSave('llm', { ...form, secretMode: 'none' }, llm).body)
      .toEqual({ base_url: 'https://other.test/v1', credential_secret_id: null });
    expect(() => buildProfileSave('llm', { ...form, secretMode: 'replace', secretId: 'not-a-uuid' }, llm)).toThrow('UUID');
  });
  it('restricts active embedding to name and timeout without generation changes', () => {
    expect(buildProfileSave('embedding', { ...initialProfileForm(embedding), name: 'Renamed' }, embedding).body)
      .toEqual({ name: 'Renamed' });
    for (const changes of [{ model: 'new-model' }, { dimension: '768' }, { distance_metric: 'other' }, { secretMode: 'none' as const }]) {
      expect(() => buildProfileSave('embedding', { ...initialProfileForm(embedding), ...changes }, embedding)).toThrow('활성 Tool 검색');
    }
  });
});
