import { getActiveOrganizationId } from './executions';
import { apiClient } from './apiClient';

export interface LibraryAuthor {
  status: 'known' | 'unknown';
  name: string | null;
  orcid?: string | null;
}

export interface LibraryLicense {
  spdx_id: string;
  url: string | null;
}

export type LibraryReviewDecision = 'approved' | 'changes_requested';

export interface LibraryReviewRequest {
  id: string;
  resource_version_id: string;
  organization_id: string;
  author_id: string;
  status: 'submitted' | 'approved' | 'changes_requested';
  decision: LibraryReviewDecision | null;
  reason: string | null;
  submitted_at: string;
  decided_by: string | null;
  decided_at: string | null;
}

export interface LibraryVersion {
  id: string;
  resource_id: string;
  version: string;
  status:
    | 'draft'
    | 'submitted'
    | 'approved'
    | 'changes_requested'
    | 'published'
    | 'withdrawn';
  author: LibraryAuthor;
  license: LibraryLicense | null;
  created_at: string;
  review_request?: LibraryReviewRequest | null;
}

export interface LibraryResource {
  id: string;
  owner_organization_id: string;
  title: string;
  resource_type: string;
  lake_id: string | null;
  visibility: 'private' | 'public';
  created_at: string;
  version: LibraryVersion | null;
}

export interface LibraryReviewDecisionInput {
  decision: LibraryReviewDecision;
  reason: string;
}

async function requireActiveOrganizationId(signal?: AbortSignal): Promise<string> {
  const organizationId = await getActiveOrganizationId(signal);
  if (!organizationId) {
    throw new Error('No se pudo determinar la organización activa.');
  }
  return organizationId;
}

export async function listLibraryResources(
  signal?: AbortSignal
): Promise<LibraryResource[]> {
  const organizationId = await requireActiveOrganizationId(signal);

  return apiClient.get<LibraryResource[]>('library/resources', {
    signal,
    headers: { 'X-Organization-ID': organizationId },
  });
}

export async function getLibraryResource(
  resourceId: string,
  signal?: AbortSignal
): Promise<LibraryResource | null> {
  const resources = await listLibraryResources(signal);
  return resources.find((resource) => resource.id === resourceId) ?? null;
}

export async function submitLibraryVersionForReview(
  versionId: string,
  signal?: AbortSignal
): Promise<LibraryReviewRequest> {
  const organizationId = await requireActiveOrganizationId(signal);

  return apiClient.post<LibraryReviewRequest>(
    `library/versions/${encodeURIComponent(versionId)}/review-requests`,
    undefined,
    {
      signal,
      headers: { 'X-Organization-ID': organizationId },
    }
  );
}

export async function decideLibraryReviewRequest(
  reviewRequestId: string,
  input: LibraryReviewDecisionInput,
  signal?: AbortSignal
): Promise<LibraryReviewRequest> {
  const reason = input.reason.trim();
  if (!reason) {
    throw new Error('Debes indicar un motivo para registrar la decisión.');
  }

  const organizationId = await requireActiveOrganizationId(signal);

  return apiClient.post<LibraryReviewRequest>(
    `library/review-requests/${encodeURIComponent(reviewRequestId)}/decision`,
    { decision: input.decision, reason },
    {
      signal,
      headers: { 'X-Organization-ID': organizationId },
    }
  );
}
