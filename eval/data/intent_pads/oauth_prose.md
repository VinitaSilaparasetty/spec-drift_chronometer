The Chronometer authenticates operators through an external OAuth 2.0 provider.
The backend exchanges the authorization code for a bearer access token over
HTTPS, stores the refresh token, and attaches the verified identity to each
governance decision. Client identifiers and redirect URIs are configured per
deployment.
