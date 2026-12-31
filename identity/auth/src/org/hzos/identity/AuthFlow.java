package org.hzos.identity;

import android.net.Uri;

/** Browser-based account authorization contract; token exchange is provider-specific. */
public interface AuthFlow {
    /**
     * Builds an authorization URI and stores one short-lived PKCE transaction.
     * The app should open the returned URI in the platform browser or a
     * standards-compliant Custom Tab and receive the registered HTTPS redirect.
     */
    Uri begin(AuthorizationRequest request) throws Exception;

    /** Returns null when the URI is not this app's pending redirect. */
    AuthorizationResult consumeRedirect(Uri callback) throws Exception;

    final class AuthorizationRequest {
        public final Uri authorizationEndpoint;
        public final String clientId;
        public final Uri redirectUri;
        public final String scope;

        public AuthorizationRequest(Uri authorizationEndpoint, String clientId,
                                    Uri redirectUri, String scope) {
            if (authorizationEndpoint == null || clientId == null
                    || clientId.isEmpty() || redirectUri == null
                    || scope == null || scope.isEmpty()) {
                throw new IllegalArgumentException("incomplete authorization request");
            }
            if (!"https".equalsIgnoreCase(authorizationEndpoint.getScheme())
                    || authorizationEndpoint.getHost() == null
                    || authorizationEndpoint.getUserInfo() != null
                    || authorizationEndpoint.getFragment() != null) {
                throw new IllegalArgumentException(
                        "authorization endpoint must be an HTTPS URL without user info or fragment");
            }
            if (!"https".equalsIgnoreCase(redirectUri.getScheme())
                    || redirectUri.getHost() == null
                    || redirectUri.getUserInfo() != null
                    || redirectUri.getFragment() != null) {
                throw new IllegalArgumentException(
                        "use a registered HTTPS app-link redirect without user info or fragment");
            }
            this.authorizationEndpoint = authorizationEndpoint;
            this.clientId = clientId;
            this.redirectUri = redirectUri;
            this.scope = scope;
        }
    }

    final class AuthorizationResult {
        public final String authorizationCode;
        public final String codeVerifier;
        public final String error;

        AuthorizationResult(String authorizationCode, String codeVerifier,
                            String error) {
            this.authorizationCode = authorizationCode;
            this.codeVerifier = codeVerifier;
            this.error = error;
        }

        public boolean isSuccess() {
            return authorizationCode != null && codeVerifier != null
                    && error == null;
        }
    }
}
