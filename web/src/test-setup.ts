import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());

// The first render compiles the app; give async queries room on a cold start.
configure({ asyncUtilTimeout: 5000 });
