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
