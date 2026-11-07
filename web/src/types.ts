/**
 * @fileoverview API resource types shared across pages.
 */

/** A spec in the spec market. */
export interface Spec {
  id: number;
  owner_id: number | null;
  owner_name: string | null;
  title: string;
  category: string;
  description: string;
  content: string;
  visibility: 'private' | 'public';
  is_preset: boolean;
  forked_from_id: number | null;
  created_at: string;
  updated_at: string;
}

/** An environment variable; the value is always masked. */
export interface EnvVar {
  id: number;
  name: string;
  scope: 'user' | 'project';
  project_id: number | null;
  sensitive: boolean;
  description: string;
  masked_value: string;
  created_at: string;
  updated_at: string;
}

/** A project and its root directory on the server. */
export interface Project {
  id: number;
  owner_id: number;
  name: string;
  description: string;
  path: string;
  is_owner: boolean;
  repos: Repo[];
  created_at: string;
}

/** A local repository attached to a project. */
export interface Repo {
  id: number;
  project_id: number;
  name: string;
  path: string;
}
