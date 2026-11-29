export type LibraryResourceVisibility = 'public' | 'private';

export type LibraryResourceVersionStatus =
  | 'draft'
  | 'submitted'
  | 'approved'
  | 'published'
  | 'withdrawn';

export interface LibraryResource {
  id: string;
  title: string;
  resource_type: string;
  visibility?:
    | LibraryResourceVisibility
    | Uppercase<LibraryResourceVisibility>
    | null;
  status?:
    | LibraryResourceVersionStatus
    | Uppercase<LibraryResourceVersionStatus>
    | null;
}
