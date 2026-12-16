/**
 * Checks the stub API's answers against the API contract (packages/contracts/openapi.json),
 * so the stub cannot drift from the real API without a test failing.
 */

import { readFileSync } from "node:fs";

import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";

const CONTRACT_URL = new URL("../../../../packages/contracts/openapi.json", import.meta.url);
const DOCUMENT_ID = "openapi.json";

const document = JSON.parse(readFileSync(CONTRACT_URL, "utf8"));

// The contract is OpenAPI 3.1, whose schemas are JSON Schema 2020-12. OpenAPI-only keywords
// (discriminator, example) are ignored rather than refused.
const ajv = new Ajv2020({ strict: false, allErrors: true, validateFormats: true });
addFormats(ajv);
ajv.addSchema(document, DOCUMENT_ID);

/** Each operation of the contract, with a pattern that matches its concrete paths. */
const operations = Object.entries(document.paths).flatMap(([template, methods]) =>
  Object.entries(methods).map(([method, operation]) => ({
    method: method.toUpperCase(),
    template,
    pattern: new RegExp(`^${template.replace(/\{[^}]+\}/g, "[^/]+")}$`),
    operation,
  })),
);

const validators = new Map();

function validatorFor(pointer) {
  let validate = validators.get(pointer);
  if (!validate) {
    validate = ajv.compile({ $ref: `${DOCUMENT_ID}#${pointer}` });
    validators.set(pointer, validate);
  }
  return validate;
}

/** The contract's operation for a request, or undefined when the contract has none. */
export function findOperation(method, pathname) {
  return operations.find((entry) => entry.method === method && entry.pattern.test(pathname));
}

/**
 * Problems with a JSON answer, as sentences; empty when it matches the contract. An answer to
 * a path or status the contract does not describe is a problem too.
 */
export function checkJsonAnswer(method, pathname, status, body) {
  const entry = findOperation(method, pathname);
  if (!entry) return [`${method} ${pathname} is not in the API contract`];
  const response = entry.operation.responses?.[String(status)];
  if (!response) return [`${method} ${entry.template} has no ${status} answer in the contract`];
  const media = response.content?.["application/json"];
  if (!media?.schema) return [];
  const escaped = entry.template.replace(/~/g, "~0").replace(/\//g, "~1");
  const pointer = `/paths/${escaped}/${method.toLowerCase()}/responses/${status}/content/application~1json/schema`;
  const validate = validatorFor(pointer);
  if (validate(body)) return [];
  return (validate.errors ?? []).map(
    (error) =>
      `${method} ${entry.template} ${status}: ${error.instancePath || "/"} ${error.message}`,
  );
}

/** Problems with a value against one named schema (for streamed events). */
export function checkSchema(name, value) {
  const validate = validatorFor(`/components/schemas/${name}`);
  if (validate(value)) return [];
  return (validate.errors ?? []).map(
    (error) => `${name}: ${error.instancePath || "/"} ${error.message}`,
  );
}
