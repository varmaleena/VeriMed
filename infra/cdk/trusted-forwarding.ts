/** The distribution identity comes from CloudFront context, never a viewer-supplied forwarding header. */
export const TRUSTED_FORWARDING = `function handler(event) {
  var request = event.request;
  var domain = event.context && event.context.distributionDomainName;
  if (!domain || !/^[a-z0-9]+\\.cloudfront\\.net$/.test(domain) || !request.headers.host || request.headers.host.value.toLowerCase() !== domain) {
    return {statusCode: 403, statusDescription: 'Forbidden', headers: {'cache-control': {value: 'no-store'}}};
  }
  request.headers['x-forwarded-host'] = {value: domain};
  request.headers['x-forwarded-proto'] = {value: 'https'};
  request.headers['x-forwarded-port'] = {value: '443'};
  delete request.headers.forwarded;
  delete request.headers.baggage;
  return request;
}`;
