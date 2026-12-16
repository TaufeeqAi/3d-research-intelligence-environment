import { configure } from "@testing-library/react";

// Whole pages render in jsdom, and a loaded machine or CI runner can take longer than the
// default second to show the first element. A wait still fails when the element never appears.
configure({ asyncUtilTimeout: 5000 });
