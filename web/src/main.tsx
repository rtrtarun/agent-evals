import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";
import { createRouter } from "./App";
import { installDemoApi } from "./demo";
import "./styles.css";

// Results never change once stored (insert-only), so cached reads stay valid.
const queries = new QueryClient({ defaultOptions: { queries: { staleTime: 60_000, retry: 1 } } });

// VITE_DEMO=1 builds the static demo for GitHub Pages (web/demo/README.md).
const demo = import.meta.env.VITE_DEMO === "1";

async function start() {
  if (demo) await installDemoApi(`${import.meta.env.BASE_URL}api.json`);
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <QueryClientProvider client={queries}>
        {demo && (
          <p className="demo-banner" role="note">
            Read-only demo of the sample results. <a href="../">How to run agent-evals on your own agent</a>
          </p>
        )}
        <RouterProvider router={createRouter(demo)} />
      </QueryClientProvider>
    </StrictMode>,
  );
}

void start();
