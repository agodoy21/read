# Deploying on Render

[Back to the README](../README.md)

`render.yaml` is the whole deployment on Render: one web service and a 1 GB disk. Nothing else is needed.

| Part | How | Why |
|---|---|---|
| Build | Render's Python runtime, `uv sync --locked --no-dev` | The same lock file the checks use. No image to maintain |
| Start | `python -m readily serve --host 0.0.0.0 --port $PORT` | The same command as on a laptop, with two options |
| What is kept | `READILY_HOME=/var/readily`, on the disk | The database and `data/` survive every deploy and restart |
| Sign-in | None | Anyone with the service's address can read the policies and spend the model key. Keep the address private |
| The log | Standard error, one line each; `READILY_LOG` sets how much | Render collects it as it is. A fault shown to her carries a reference that finds it in the log |
| Health | `/healthz` | Open, says nothing about the data, and answers only if the database does |
| Deploys | After the `checks` workflow passes on `main` | A commit that fails its tests is never served |
| Keys | Typed into the dashboard once | No secret is in the repository |

To deploy:

1. Push `main`.
2. In the Render dashboard, in the workspace that should own it: **New**, **Blueprint**, pick this repository. Render asks for the two keys and shows what it will create and what it costs.
3. Open the service's address.
4. Put the library on the disk. Either add the policies from the **Policies** page, or copy what is already on a laptop and restart the service:

```bash
ssh srv-XXXX@ssh.oregon.render.com mkdir -p /var/readily/data
```

```bash
scp -s readily.sqlite srv-XXXX@ssh.oregon.render.com:/var/readily/readily.sqlite
```

```bash
scp -s -r data/policies data/guides data/forms srv-XXXX@ssh.oregon.render.com:/var/readily/data/
```

The address before the colon is the service's own; the dashboard shows it under **Connect**, **SSH**.

Three things to know. The service runs as one instance, because the database is one file and reviews run inside the web process. A deploy restarts it: a review that is running keeps its finished rows and is resumed with **Run**, and a Guide being read is read again. The disk is snapshotted by Render once a day.
