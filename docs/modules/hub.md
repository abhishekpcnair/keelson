# Hub: Model Catalog and Model Registry

Kubeflow Hub has two parts. Keelson wraps each one as a module, from `applications/hub` at the
pinned `kubeflow/manifests` tag. Both modules are **off by default**. Wave 40.

This page is not yet verified end to end.

## Model Catalog (`model-catalog`)

Turn it on:

```yaml
modules:
  model-catalog:
    enabled: true
```

It installs upstream's `applications/hub/overlays/model-catalog` into `kubeflow`:
- the catalog server (`Deployment/model-catalog-server`) and its Service;
- the demo model, MCP and skill lists, as ConfigMaps;
- a PostgreSQL StatefulSet on an `emptyDir`. Its data is lost on restart; the server reads the lists again.

It has no gateway route. Other Kubeflow components call it inside the cluster.

### The demo performance data is dropped

Upstream's demo overlay adds an init container, `perf-data-init`. It unpacks demo performance
data, and its `busybox` image has no tag. Keelson pins everything (hard rule 3) and never sets an
image, so it can't pin that one. A headed patch removes the init container and the
`--performance-metrics` argument that reads its output. The demo model lists stay.
`make kustomize-check` fails if upstream changes that init container, or if any image is left
without a tag.

### Not for production

The bundled PostgreSQL uses upstream's literal Secret `model-catalog-postgres`
(`postgres`/`postgres`). Anyone who reads the upstream manifests knows it. Use it for evaluation only.
