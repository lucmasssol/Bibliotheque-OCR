# Bibliotheque OCR

A local Windows app that turns a photo of book spines into a CSV inventory. Azure Content Understanding extracts text, and GPT-4.1 suggests titles and authors. Edit the results before export: **suggestions can be wrong or incomplete**.

![App interface with example books](screenshot.png)

## Requirements

- Windows, [Python 3](https://www.python.org/downloads/windows/) and [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli-windows). No additional Python packages are needed.
- An Azure subscription and a [Microsoft Foundry resource](https://learn.microsoft.com/azure/ai-services/content-understanding/quickstart/use-rest-api) supporting Content Understanding and Azure OpenAI, with GPT-4.1 deployed on the same resource. The deployment must support structured outputs.
- Resource-level data permissions to analyze and delete Content Understanding results and call Azure OpenAI. The **Foundry User** role includes these permissions; management roles alone may not. Private resources also require network access.

The `prebuilt-read` analyzer requires no custom analyzer or embedding model. Azure usage may incur charges.

## Run locally

Clone the repository (or download and extract the ZIP):

```powershell
git clone https://github.com/lucmasssol/Bibliotheque-OCR.git
cd Bibliotheque-OCR
az login
az account set --subscription "YOUR_SUBSCRIPTION_NAME_OR_ID"
```

Find your **resource endpoint**, not your Foundry project endpoint:

```powershell
az cognitiveservices account show --name "YOUR_RESOURCE_NAME" --resource-group "YOUR_RESOURCE_GROUP" --query properties.endpoint --output tsv
```

In the same PowerShell window, use your endpoint and GPT-4.1 deployment name:

```powershell
$env:CONTENT_UNDERSTANDING_ENDPOINT = "https://YOUR-RESOURCE.cognitiveservices.azure.com"
$env:AZURE_OPENAI_DEPLOYMENT = "gpt-4.1"
python app.py
```

`AZURE_OPENAI_DEPLOYMENT` defaults to `gpt-4.1`. Set these variables again in each new terminal before starting the app. No Azure key is stored in the project; authentication uses your Azure CLI session.

Open **http://127.0.0.1:8765**, select a JPG or PNG up to 15 MB, and click **Analyse**. Review and edit the results, then click **CSV**. The uppercase UTF-8 CSV is saved to your Windows Downloads folder without overwriting existing files. Stop the server with `Ctrl+C`.

## Privacy and limitations

The image is sent to Azure Content Understanding and the extracted text to Azure OpenAI. A Global model deployment may process data outside the resource region. The app requests deletion of the OCR result and reports if deletion is not confirmed; results may be retained for up to 24 hours. Review your organization's data policies before uploading sensitive images.

The server listens only on `127.0.0.1` and is not intended for public exposure. Orange borders flag some uncertain suggestions, but all results need review. Spreadsheet formula-like values are prefixed with an apostrophe.

For connection errors, check the endpoint, Azure CLI login, resource-level data permissions and network access. For model errors, check the deployment name and quota.

## Tests

```powershell
python -m unittest -v
```

Tests use mocked Azure responses and do not verify your account's permissions or quota.
