# 0007. Angular front end

- Status: Accepted
- Date: 2026-12-09

## Context

The front end is a single chat page: a conversation, answers with clickable citations, follow-up suggestions, an access code, and clear loading, error and limit states.

## Decision

Build it with Angular and TypeScript, in the current style: standalone components, signals and the built-in control flow, with no NgModules. It is built to static files and served from S3 + CloudFront.

## Alternatives considered

- **React with Vite:** lighter for a single page, with more choices left to the developer.

## Consequences

- An opinionated structure (components, services, dependency injection, `HttpClient`) and TypeScript by default.
- Slightly more scaffolding than a minimal React page.
- Model output is untrusted: answers are rendered as text or sanitized markdown, never as raw HTML.
