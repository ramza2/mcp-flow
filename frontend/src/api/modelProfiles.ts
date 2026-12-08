/** Model profile API helpers — docs/06 / backend model_profiles router. */

import { apiRequest } from './client';
import type { ListParams, LLMProfileDto, LLMProfileListDto, EmbeddingProfileDto, EmbeddingProfileListDto } from './types';

export function listLLMProfiles(params: ListParams = {}) {
  return apiRequest<LLMProfileListDto>('/model-profiles/llm', {
    query: {
      page: params.page ?? 1,
      page_size: params.page_size ?? 100,
      sort: params.sort ?? 'name',
      q: params.q,
    },
    signal: params.signal,
  });
}

export function listEmbeddingProfiles(params: ListParams = {}) {
  return apiRequest<EmbeddingProfileListDto>('/model-profiles/embeddings', {
    query: {
      page: params.page ?? 1,
      page_size: params.page_size ?? 100,
      sort: params.sort ?? 'name',
      q: params.q,
    },
    signal: params.signal,
  });
}

export function getLLMProfile(id: string, signal?: AbortSignal) {
  return apiRequest<LLMProfileDto>(`/model-profiles/llm/${encodeURIComponent(id)}`, { signal });
}

export function getEmbeddingProfile(id: string, signal?: AbortSignal) {
  return apiRequest<EmbeddingProfileDto>(`/model-profiles/embeddings/${encodeURIComponent(id)}`, { signal });
}

/** Existing ADMIN mutation endpoints. The shared client handles session/CSRF. */
export interface ModelProfileWriteFields {
  name: string;
  provider: string;
  model: string;
  base_url: string;
  credential_secret_id?: string | null;
  request_timeout_ms: number | null;
}

export interface EmbeddingProfileWriteFields extends ModelProfileWriteFields {
  dimension: number;
  distance_metric: string;
}

export function createLLMProfile(body: ModelProfileWriteFields) {
  return apiRequest<LLMProfileDto>('/model-profiles/llm', { method: 'POST', body });
}

export function createEmbeddingProfile(body: EmbeddingProfileWriteFields) {
  return apiRequest<EmbeddingProfileDto>('/model-profiles/embeddings', { method: 'POST', body });
}

export function updateLLMProfile(id: string, version: number, body: Partial<ModelProfileWriteFields>) {
  return apiRequest<LLMProfileDto>(`/model-profiles/llm/${encodeURIComponent(id)}`, {
    method: 'PATCH', headers: { 'If-Match': String(version) }, body,
  });
}

export function updateEmbeddingProfile(id: string, version: number, body: Partial<EmbeddingProfileWriteFields>) {
  return apiRequest<EmbeddingProfileDto>(`/model-profiles/embeddings/${encodeURIComponent(id)}`, {
    method: 'PATCH', headers: { 'If-Match': String(version) }, body,
  });
}

/** Ephemeral provider probe result, not a persisted profile status. */
export interface ModelProfileConnectionResult {
  success: boolean;
  latency_ms: number | null;
  provider: string;
  model: string;
  checked_at: string;
  error_code: string | null;
  error_message: string | null;
}

export function testLLMProfileConnection(id: string, signal?: AbortSignal) {
  return apiRequest<ModelProfileConnectionResult>(
    `/model-profiles/llm/${encodeURIComponent(id)}/connection-tests`, { method: 'POST', signal },
  );
}

export function testEmbeddingProfileConnection(id: string, signal?: AbortSignal) {
  return apiRequest<ModelProfileConnectionResult>(
    `/model-profiles/embeddings/${encodeURIComponent(id)}/connection-tests`, { method: 'POST', signal },
  );
}

/** Switch Tool-search embedding configuration. May enqueue background rebuilds. */
export function activateEmbeddingProfileForTools(id: string, version: number) {
  return apiRequest<EmbeddingProfileDto>(
    `/model-profiles/embeddings/${encodeURIComponent(id)}/activate-for-tools`, {
      method: 'POST', headers: { 'If-Match': String(version) },
    },
  );
}
