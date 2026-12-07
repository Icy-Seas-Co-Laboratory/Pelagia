import { resolve } from '$app/paths';

/** Resolve a workspace path relative to the configured web mount. */
export function appPath(path: `/${string}`): string {
  return (resolve as (pathname: `/${string}`) => string)(path);
}
