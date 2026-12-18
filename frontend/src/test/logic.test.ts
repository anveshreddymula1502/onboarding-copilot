// @vitest-environment node
// (Node's WebCrypto provides crypto.subtle, which the PKCE helper needs.)
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api";
import { pkceChallenge } from "../auth";
import { DEFAULT_REQUEST, fromForm, toForm } from "../requestForm";

describe("pkceChallenge", () => {
  it("matches the RFC 7636 appendix B example", async () => {
    expect(await pkceChallenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")).toBe(
      "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    );
  });
});

describe("request form conversion", () => {
  it("round-trips the default request", () => {
    expect(fromForm(toForm(DEFAULT_REQUEST))).toEqual(DEFAULT_REQUEST);
  });

  it("splits lists on newlines and commas and drops blanks", () => {
    const values = toForm(DEFAULT_REQUEST);
    values.scopes = "openid, profile\n\n email ";
    values.pkce_method = "";
    const request = fromForm(values);
    expect(request.scopes).toEqual(["openid", "profile", "email"]);
    expect(request.pkce_method).toBeNull();
  });
});

describe("api client", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(status: number, body: unknown) {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("sessionStorage", { getItem: () => null, removeItem: () => {}, setItem: () => {} });
    return fetchMock;
  }

  it("turns the API error format into ApiError", async () => {
    stubFetch(409, { error: { code: "version_conflict", message: "Workflow has changed", details: null } });
    const error = await api.cancel("wf-1", 3, "no").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, code: "version_conflict", message: "Workflow has changed" });
  });

  it("sends an Idempotency-Key on state-changing calls only", async () => {
    const fetchMock = stubFetch(200, {});
    await api.retry("wf-1", 2);
    await api.getWorkflow("wf-1");
    const [postHeaders, getHeaders] = fetchMock.mock.calls.map((c) => c[1].headers);
    expect(postHeaders["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(getHeaders["Idempotency-Key"]).toBeUndefined();
  });
});
