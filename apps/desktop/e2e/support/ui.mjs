/**
 * What the specs share: finding things the way a person reads the screen (headings, buttons
 * and fields by their text), moving around the app, signing in, and asking the stub API what
 * the app sent.
 */

import process from "node:process";
import { browser, $, expect } from "@wdio/globals";

import { appDirs } from "./app.mjs";
import { SUBJECT } from "./data.mjs";

/** The webview's origins, as the stub sees them in requests. */
export const DESKTOP_ORIGINS = ["tauri://localhost", "http://tauri.localhost"];

export const LONG = 30_000;

export function stubUrl() {
  const url = process.env.E2E_STUB_URL;
  if (!url) throw new Error("E2E_STUB_URL is not set; run the specs through wdio.conf.mjs");
  return url;
}

/** The directories of the app in this session (set up by wdio.conf.mjs). */
export function sessionDirs() {
  return appDirs(process.env.E2E_SESSION_ROOT);
}

export function importFile() {
  return process.env.RESEARCH_DESKTOP_E2E_PICK;
}

function literal(text) {
  // XPath 1.0 has no escapes: quote with whichever quote the text does not contain.
  return text.includes('"') ? `'${text}'` : `"${text}"`;
}

export const heading = (text) => $(`//h1[normalize-space()=${literal(text)}]`);
export const button = (text) => $(`//button[normalize-space()=${literal(text)}]`);
export const link = (text) => $(`//a[normalize-space()=${literal(text)}]`);
/** The innermost element whose text contains `text` (text split by inline tags included). */
export const textOnScreen = (text) => {
  const has = `contains(normalize-space(.), ${literal(text)})`;
  return $(`//body//*[not(self::script) and not(self::style)][${has} and not(*[${has}])]`);
};
export const region = (role, name) => $(`//${role}[@aria-label=${literal(name)}]`);

/** The input a visible label names, the way assistive technology finds it. */
export async function field(label) {
  const element = $(`//label[normalize-space()=${literal(label)}]`);
  await element.waitForExist({ timeout: LONG });
  const target = await element.getAttribute("for");
  return $(`//*[@id=${literal(target)}]`);
}

/** Moves within the app without reloading it (the desktop app routes by the URL's hash). */
export async function goTo(appPath) {
  await browser.execute((next) => {
    window.location.hash = next;
  }, appPath);
}

export async function currentPath() {
  return browser.execute(() => window.location.hash.replace(/^#/, ""));
}

export async function signIn(subject = SUBJECT) {
  await heading("Sign in").waitForDisplayed({ timeout: LONG });
  const input = await field("User subject");
  await input.setValue(subject);
  await button("Sign in").click();
}

export async function signInAndWaitForHome() {
  await signIn();
  await textOnScreen("World models").waitForDisplayed({ timeout: LONG });
}

export async function stubState() {
  const response = await fetch(`${stubUrl()}/__stub/state`);
  return response.json();
}

export async function setStubVariant(variant) {
  const response = await fetch(`${stubUrl()}/__stub/variant`, {
    method: "POST",
    body: JSON.stringify({ variant }),
  });
  if (!response.ok) throw new Error(`the stub refused variant ${variant}`);
}

/**
 * The app kept to the API contract in this session: every answer it was given matched the
 * contract, and it asked for nothing the journeys do not cover.
 */
export async function expectContractKept() {
  const state = await stubState();
  expect(state.problems).toEqual([]);
  expect(state.unanswered).toEqual([]);
}
