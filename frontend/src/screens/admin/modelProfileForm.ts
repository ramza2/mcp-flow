import type { LLMProfileDto, EmbeddingProfileDto } from '../../api/types';
import type { ModelProfileWriteFields, EmbeddingProfileWriteFields } from '../../api/modelProfiles';

export type ProfileKind = 'llm' | 'embedding';
export type ModelProfile = LLMProfileDto | EmbeddingProfileDto;
export type ProfileForm = {
  name: string; provider: string; model: string; base_url: string;
  timeout: string; dimension: string; distance_metric: string;
  secretMode: 'keep' | 'none' | 'replace'; secretId: string;
};

export function isActiveEmbedding(profile?: ModelProfile): boolean {
  return !!profile && 'dimension' in profile && profile.is_active_for_tools;
}

export function initialProfileForm(profile?: ModelProfile): ProfileForm {
  return {
    name: profile?.name ?? '',
    provider: profile?.provider ?? 'OPENAI_COMPATIBLE',
    model: profile?.model ?? '',
    base_url: profile?.base_url ?? '',
    timeout: profile?.request_timeout_ms?.toString() ?? '',
    dimension: profile && 'dimension' in profile ? String(profile.dimension) : '',
    distance_metric: profile && 'dimension' in profile ? profile.distance_metric : 'cosine',
    secretMode: profile ? 'keep' : 'none',
    secretId: '',
  };
}

export type SavePlan =
  | { kind: 'llm'; mode: 'create'; body: ModelProfileWriteFields }
  | { kind: 'embedding'; mode: 'create'; body: EmbeddingProfileWriteFields }
  | { kind: 'llm'; mode: 'update'; body: Partial<ModelProfileWriteFields> }
  | { kind: 'embedding'; mode: 'update'; body: Partial<EmbeddingProfileWriteFields> };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function integer(text: string, minimum: number, maximum: number, message: string) {
  const value = Number(text);
  if (!/^\d+$/.test(text) || !Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new Error(message);
  }
  return value;
}

export function buildProfileSave(kind: ProfileKind, form: ProfileForm, existing?: ModelProfile): SavePlan {
  if (existing && (('dimension' in existing) !== (kind === 'embedding'))) {
    throw new Error('프로필 유형이 일치하지 않습니다.');
  }
  const name = form.name.trim();
  if (!name || name.length > 255) throw new Error('이름은 1~255자로 입력하세요.');
  const timeoutText = form.timeout.trim();
  const timeout = timeoutText === '' ? null :
    integer(timeoutText, 1000, 300000, '요청 제한 시간은 1000~300000 ms의 정수로 입력하세요.');
  // Active search configuration changes can enqueue background inference.
  // This UI step deliberately permits only non-generation fields on that record.
  if (existing && isActiveEmbedding(existing)) {
    if (form.provider !== existing.provider || form.model !== existing.model ||
        form.base_url !== existing.base_url || form.secretMode !== 'keep' ||
        !('dimension' in existing) || form.dimension !== String(existing.dimension) ||
        form.distance_metric !== existing.distance_metric) {
      throw new Error('활성 Tool 검색 프로필의 검색 설정 변경은 이 단계에서 지원하지 않습니다.');
    }
    const body: Partial<EmbeddingProfileWriteFields> = {};
    if (name !== existing.name) body.name = name;
    if (timeout !== existing.request_timeout_ms) body.request_timeout_ms = timeout;
    if (!Object.keys(body).length) throw new Error('변경된 내용이 없습니다.');
    return { kind: 'embedding', mode: 'update', body };
  }
  const provider = form.provider.trim();
  const model = form.model.trim();
  const base_url = form.base_url.trim();
  if (!provider || provider.length > 128) throw new Error('Provider는 1~128자로 입력하세요.');
  if (!model || model.length > 255) throw new Error('모델명은 1~255자로 입력하세요.');
  if (!existing || base_url !== existing.base_url) {
    try {
      const url = new URL(base_url);
      if (base_url.length > 2048 || !/^https?:\/\//i.test(base_url) ||
          !['http:', 'https:'].includes(url.protocol) || !url.hostname ||
          url.username || url.password || /[\s\\?#]/.test(base_url)) throw new Error();
    } catch {
      throw new Error('Base URL은 인증정보·쿼리·fragment 없는 HTTP(S) 주소로 입력하세요.');
    }
  }
  if (existing?.credential_secret_id && form.secretMode === 'keep' &&
      (base_url !== existing.base_url || provider !== existing.provider)) {
    throw new Error('주소 또는 Provider 변경 시 Secret 참조를 명시적으로 다시 지정하거나 해제하세요.');
  }
  let secret: string | null | undefined;
  if (form.secretMode === 'replace') {
    secret = form.secretId.trim();
    if (!UUID.test(secret)) throw new Error('기존 Secret의 UUID를 입력하세요. 인증정보 원문은 입력하지 마세요.');
  } else if (form.secretMode === 'none') secret = null;
  else if (!existing) throw new Error('새 프로필의 Secret 참조 방식을 선택하세요.');

  const fields: ModelProfileWriteFields = {
    name, provider, model, base_url, request_timeout_ms: timeout,
    ...(secret !== undefined ? { credential_secret_id: secret } : {}),
  };
  if (kind === 'embedding') {
    const dimension = integer(form.dimension.trim(), 1, 2147483647, '차원은 양의 정수로 입력하세요.');
    const distance_metric = form.distance_metric.trim();
    if (!distance_metric || distance_metric.length > 64) throw new Error('거리 척도를 1~64자로 입력하세요.');
    const all: EmbeddingProfileWriteFields = { ...fields, dimension, distance_metric };
    if (!existing) return { kind, mode: 'create', body: all };
    return { kind, mode: 'update', body: changedFields(all, existing) };
  }
  if (!existing) return { kind, mode: 'create', body: fields };
  return { kind, mode: 'update', body: changedFields(fields, existing) };
}

function changedFields<T extends ModelProfileWriteFields>(fields: T, existing: ModelProfile): Partial<T> {
  const entries = Object.entries(fields).filter(([key, value]) =>
    value !== existing[key as keyof ModelProfile]);
  if (!entries.length) throw new Error('변경된 내용이 없습니다.');
  return Object.fromEntries(entries) as Partial<T>;
}
