export function buildDesktopCspHeader(
  backendOrigin: string,
  isDev: boolean
): string {
  const originUrl = new URL(backendOrigin);
  const wsOrigin = `ws://${originUrl.host}`;

  const scriptSrc = isDev
    ? `script-src 'self' 'unsafe-inline' ${backendOrigin}`
    : `script-src 'self' ${backendOrigin}`;

  const connectSrc = isDev
    ? `connect-src 'self' ${backendOrigin} ${wsOrigin}`
    : `connect-src 'self' ${backendOrigin}`;

  return [
    `default-src 'self' ${backendOrigin}`,
    scriptSrc,
    `style-src 'self' 'unsafe-inline' ${backendOrigin}`,
    `img-src 'self' ${backendOrigin} data: blob:`,
    `media-src 'self' ${backendOrigin} blob:`,
    `font-src 'self' ${backendOrigin} data:`,
    connectSrc,
    `object-src 'none'`,
    `base-uri 'self'`,
    `frame-ancestors 'none'`,
  ].join('; ');
}

export function isAllowedAppUrl(targetUrl: string, allowedOrigin: string): boolean {
  try {
    const parsedTarget = new URL(targetUrl);
    const parsedAllowed = new URL(allowedOrigin);
    if (parsedTarget.protocol !== 'http:' && parsedTarget.protocol !== 'https:') {
      return false;
    }
    return parsedTarget.origin === parsedAllowed.origin;
  } catch {
    return false;
  }
}
