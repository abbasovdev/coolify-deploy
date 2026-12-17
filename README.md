# coolify-deploy

GitHub Action that creates or updates an app in Coolify and deploys the commit that triggered it.

## Add an app

1. Add a `Dockerfile` and a `coolify.json` to its repository:

   ```json
   {
     "domains": ["https://notes.abbasov.dev"],
     "port": 80
   }
   ```

2. Add `.github/workflows/deploy.yml`:

   ```yaml
   name: Deploy

   on:
     push:
       branches: [main]

   permissions:
     contents: read

   concurrency:
     group: deploy

   jobs:
     deploy:
       runs-on: ubuntu-latest
       steps:
         - uses: actions/checkout@v7
         - uses: abbasovdev/coolify-deploy@main
           with:
             token: ${{ secrets.COOLIFY_TOKEN }}
   ```

3. Save the Coolify token in that repository: `gh secret set COOLIFY_TOKEN`
4. Push to `main`.

Coolify's GitHub App needs access to the repository.

Coolify checks that `/` answers before it switches to the new version. Set `"health_check_path"` in `coolify.json` to check another path. The image must contain `curl` or `wget`.

Secrets an app needs are entered in Coolify, never in `coolify.json`.

## Test

```
make test
```
