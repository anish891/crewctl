# Enterprise Agent Orchestrator (`crewctl`)

An enterprise-grade, **no-code AI agent orchestration framework** built on top of CrewAI. It allows organizations to orchestrate teams of specialized AI agents to execute complex, multi-system workflows using simple text configurations (`.yaml` files).

---

## 🎯 When to Use `crewctl` vs. `crewai`

Understanding the landscape of AI frameworks helps identify where this orchestrator excels compared to writing vanilla CrewAI code:

| Feature / Aspect | `crewai` (Vanilla) | `crewctl` (This Framework) |
| :--- | :--- | :--- |
| **Configuration** | Code-first. Requires writing verbose Python files to declare agents, tasks, and crews. | **No-Code / Configuration-first**. Define your entire workforce in simple, readable YAML files (`agents.yaml`, `tasks.yaml`). |
| **Security & Access Control** | None out of the box. Agents can call any Python functions or tools imported in scope. | **Enterprise Security & Guardrails**. Built-in RBAC (`rbac.yaml`), Input PII Redaction, Prompt Injection defense, Human-in-the-Loop (HITL) tool approval, and Output Secret Masking (`security/guardrails.py`). |
| **Observability & Persistent History** | Basic terminal logs or third-party integrations (e.g. Agentops). | **Full Observability & Persistent History**. Embedded SQLite database (`history.db`), terminal TUI dashboard, CLI run history (`crewctl history`), report exporter (`crewctl report`), audit player (`crewctl audit`), and Web UI (`crewctl ui`). |
| **Token Tracing & Accounting** | Generic or non-existent token tallies. | **Pure Input & Output Token Tracing**. `tiktoken` encoding for accurate input token (`tokens_in`) and output token (`tokens_out`) count tracking (`utils/cost.py`). |
| **Data / RAG Ingestion** | Requires writing custom Python loaders and chunkers manually. | **Declarative Knowledge Base**. Configure local PDFs/Confluence in `memory.yaml` and index automatically using `crewctl index`. |
| **Enterprise Connectors** | Must write manual code to integrate Jira, SAP, ServiceNow, Outlook, etc. | **Pre-built Connectors**. Standard suite of enterprise-grade integrations (Jira, SAP, ServiceNow, Outlook, SharePoint) usable via YAML. |

---

## 🏢 4 Detailed Enterprise Workflow Examples

These examples illustrate how different agents collaborate from start to end to solve real business challenges.

### Example 1: Corporate Financial Auditing & SEC Compliance
*   **Business Problem:** A compliance department needs to continuously monitor SEC filings, audit internal financial records, and flag compliance anomalies against regulatory frameworks.
*   **The Workflow:**
    ```
    [SEC Filing/Ledger PDF Uploaded] 
          │
          ▼
    [1. SEC Data Ingester Agent] ──(Extracts Balance Sheet details)──► [2. Internal Audit Auditor Agent]
                                                                               │
                                                                       (Matches ledger items)
                                                                               │
                                                                               ▼
    [Report Compiled] ◄──(Validates SOX compliance)── [3. Compliance Inspector Agent]
    ```
    *   **Agent 1 (SEC Data Ingester):** Uses `knowledge.search` to scan SEC filings and extract target financial metrics (debts, equity, revenue).
    *   **Agent 2 (Internal Audit Auditor):** Uses `sap.query_inventory` or SQL database queries to match internal transactional ledgers against the SEC filing numbers.
    *   **Agent 3 (Compliance Inspector):** Cross-references discrepancies with stored Sarbanes-Oxley (SOX) compliance rules in the local RAG vector store and compiles a PDF audit report.
*   **End Output:** A detailed Compliance Audit Report highlighting any financial anomalies or compliance risks.

---

### Example 2: Enterprise IT Service Triage & Patching (ServiceNow to Jira)
*   **Business Problem:** Helpdesks spend hundreds of hours triaging tickets, identifying bugs, creating tickets for developers, and replying to users.
*   **The Workflow:**
    ```
    [ServiceNow Incident Triggered]
          │
          ▼
    [1. Support Triage Agent] ──(Parses system error messages)──► [2. Database Diagnostics Agent]
                                                                              │
                                                                   (Queries database logs)
                                                                              │
                                                                              ▼
    [Confirmation Email] ◄──(Updates status & files bug)── [3. System Administrator Agent]
    ```
    *   **Agent 1 (Support Triage):** Fetches the incident payload via the `servicenow` connector, identifies the system error codes, and summarizes the affected user details.
    *   **Agent 2 (Database Diagnostics):** Uses the database connector to inspect recent server errors matching the incident timestamp.
    *   **Agent 3 (System Administrator):** Creates a high-priority bug ticket in Jira via the `jira` connector, updates the ServiceNow incident status, and sends a diagnostic summary to the customer via `outlook.send_email`.
*   **End Output:** Automatically filed developer bug report in Jira, updated ServiceNow ticket, and customer status update email.

---

### Example 3: Automated Procurement & SAP Invoice Matching
*   **Business Problem:** Accounts Payable departments must manually match incoming vendor invoice documents against SAP Purchase Orders (PO) to verify prices before making payments.
*   **The Workflow:**
    ```
    [Inbound Vendor Invoice PDF]
          │
          ▼
    [1. Invoice Extractor Agent] ──(Extracts Line Items & PO #)──► [2. SAP Purchase Order Auditor Agent]
                                                                               │
                                                                    (Fetches matching POs)
                                                                               │
                                                                               ▼
    [Approval Released] ◄──(Flags matching issues)── [3. Financial Approver Agent]
    ```
    *   **Agent 1 (Invoice Extractor):** Parses vendor invoices from a local folder, extracting total costs, line items, and Purchase Order numbers.
    *   **Agent 2 (SAP Purchase Order Auditor):** Connects to SAP using the `sap` connector, retrieves the corresponding PO records, and compares line item prices.
    *   **Agent 3 (Financial Approver):** Checks for price variances. If the variance is under 2%, it calls SAP transaction tools to release the payment. If above 2%, it flags the invoice for manual review.
*   **End Output:** Invoice automatically approved/paid in SAP, or routed to a manual queue with detailed discrepancy reasons.

---

### Example 4: Customer Feedback Analysis & CRM Enrichment
*   **Business Problem:** Customer success teams need to process hundreds of customer survey feedbacks, categorize issues, update CRM profiles, and trigger escalations.
*   **The Workflow:**
    ```
    [Feedback Survey Received]
          │
          ▼
    [1. Sentiment Classifier Agent] ──(Extracts core frustration)──► [2. Solutions Engineer Agent]
                                                                                │
                                                                     (Queries knowledge base)
                                                                                │
                                                                                ▼
    [Salesforce/CRM Updated] ◄──(Schedules follow-up email)── [3. Account Manager Agent]
    ```
    *   **Agent 1 (Sentiment Classifier):** Reads survey text, scores customer sentiment (positive, neutral, negative), and tags topics (billing, usability, bug).
    *   **Agent 2 (Solutions Engineer):** For negative responses, searches the local Confluence knowledge database (`knowledge.search`) for troubleshooting guides.
    *   **Agent 3 (Account Manager):** Logs the sentiment and tags into the customer CRM database, drafts a personalized recovery email via Outlook, and schedules a follow-up task.
*   **End Output:** Auto-enriched CRM profiles and personalized response drafts generated instantly.

---

## 🛠️ Step-by-Step Setup Guide

Follow these steps to set up the orchestrator on your local machine.

### Prerequisites
Make sure you have python installed. You can check this by running:
```bash
python --version
```
*(If Python is not installed, download **Python 3.12** from [python.org](https://www.python.org/downloads/)).*

---

### Step 1: Download the Project
Clone this repository to your computer and change to its directory:
```bash
git clone <repository_url>
cd enterprise-agent
```

### Step 2: Create a Virtual Environment
A virtual environment ensures the project's dependencies do not interfere with other software on your system.

*   **On macOS or Linux:**
    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    ```
*   **On Windows (Command Prompt):**
    ```cmd
    python -m venv .venv
    .venv\Scripts\activate.bat
    ```
*   **On Windows (PowerShell):**
    ```powershell
    python -m venv .venv
    .venv\Scripts\Activate.ps1
    ```

### Step 3: Install the Package
Install all required libraries and dependencies:
```bash
pip install -e .
```

### Step 4: Configure API Credentials & Environment

#### 🚀 Minimum Setup (Quick Start)
To run a basic agent workspace, you only need credentials for **one** LLM provider (e.g. Azure OpenAI, OpenAI direct, Anthropic, or Gemini). Infrastructure components (Redis, PostgreSQL) and connectors (Jira, SAP, web search) are optional and only needed when using those specific features.

Copy the minimal template to `.env`:
```bash
cp .env.example.minimal .env
```
Then edit `.env` with your API key for your chosen provider:

* **Azure OpenAI (Default in `config.yaml`):**
  ```bash
  AZURE_OPENAI_API_KEY="your-azure-openai-api-key"
  AZURE_OPENAI_ENDPOINT="https://your-resource-name.cognitiveservices.azure.com"
  ```
* **OpenAI Direct:**
  ```bash
  export OPENAI_API_KEY="your-openai-api-key"
  ```
* **Anthropic Models:**
  ```bash
  export ANTHROPIC_API_KEY="your-anthropic-api-key"
  ```
* **Google Gemini Models:**
  ```bash
  export GEMINI_API_KEY="your-gemini-api-key"
  ```

#### ⚙️ Full Setup (Integrations & Infrastructure)
If you are enabling optional features such as Redis caching, PostgreSQL persistence, external search tools, or enterprise connectors (Jira, SAP, ServiceNow, SharePoint, Outlook), use the full sample file:
```bash
cp .env.example.full .env
```

---


### Step 5: Configure the Workforce (No-Code Configuration)

You can construct or scaffold your configuration files using either built-in templates or by editing the YAML configuration files directly in the root directory.

#### A. Scaffold from a Template (Recommended for Beginners)
The framework ships with pre-built workforce templates for common enterprise roles. You can scaffold a template directly in your current directory:
```bash
# Available templates: it-support, hr-onboarding, data-analysis
crewctl new --template it-support
```
This will automatically generate starter configurations for you.

#### B. Direct YAML Configuration Structure
You can customize the `.yaml` files in the root folder using any text editor:

1.  **`config.yaml`**: Set global parameters (default LLM model, execution style like `sequential` or `parallel`, etc.).
2.  **`agents.yaml`**: Define your agent workforce roles, goals, backstories, and allowed tools.
    ```yaml
    lead_researcher:
      role: Lead Web Research Analyst
      goal: Find and synthesize information using web tools.
      backstory: You are a master researcher librarian and web investigator.
      llm: azure/gpt-4o
      tools:
        - web_search.search
        - web_search.scrape_page
    ```
3.  **`tasks.yaml`**: Define the concrete sequence of tasks, matching agents to actions, specifying expected outputs, and creating execution dependencies.
    ```yaml
    perform_web_search:
      agent: lead_researcher
      description: Search the web for "Key trends in AI agent orchestrators".
      expected_output: A detailed synthesis of AI trends and sources.
      depends_on: [] # Empty because it runs first
    ```
4.  **`rbac.yaml`**: Role-Based Access Control list. You must authorize which agent roles are allowed to run which tool/connector methods.
    ```yaml
    roles:
      lead_web_research_analyst:   # the agent's role, not its key in agents.yaml
        allowed_tools:
          - web_search.search
          - web_search.scrape_page
    ```
5.  **`memory.yaml`**: Configure documents (PDFs, Confluence pages, SharePoint directories) to be indexed for RAG retrieval.

---

### Step 6: Start Ingestion & Execution

1.  **Ingest Knowledge Sources (Optional RAG Ingestion):**
    If you configured PDF/Confluence files in `memory.yaml`, ingest them into the vector database:
    ```bash
    crewctl index
    ```
    *This computes source hashes, chunks text incrementally, and saves it to a local vector store.*

2.  **Run the Workflows:**
    Execute the entire agent crew:
    ```bash
    crewctl run
    ```
    *All agent thoughts, tool execution results, input/output token counts, and guardrail validations will stream directly to your terminal.*

---

## 🛡️ Guardrails & Pure Token Tracing

The framework enforces security policies across three execution layers via `security/guardrails.py` and `security/rbac.py`:

```
   ┌──────────────────────┐      ┌──────────────────────┐      ┌──────────────────────┐
   │   Input Guardrails   │ ───► │  Runtime Guardrails  │ ───► │  Output Guardrails   │
   │ PII Masking & Injection│     │ RBAC & HITL Approval │      │ Secret & Key Redaction│
   └──────────────────────┘      └──────────────────────┘      └──────────────────────┘
```

1. **Input Guardrails (`validate_and_sanitize_input`, `wrap_untrusted`)**:
   - **PII Redaction**: Masks SSNs and credit card numbers in task descriptions. Emails and phone numbers are kept, because tasks often need them (for example as a recipient).
   - **Prompt Injection**: Web pages, search results, documents and earlier task outputs are marked as untrusted data, and known attack phrases are removed. This reduces the risk but cannot rule it out, so **do not give an agent that reads the web any file or write tools**.

2. **Runtime & Tool Guardrails (`run_guarded` in `connectors/base.py`)**:
   - **Role-Based Access Control**: Every tool call is checked against `rbac.yaml`. A missing or invalid file, or an unlisted role, denies the call.
   - **Human-in-the-Loop (HITL)**: Every tool that is not read-only asks for approval in the terminal. Tools count as read-only if their method name starts with `get_`, `read_`, `list_`, `search` or `scrape_`. Without a terminal, the call is denied.
   - **File access**: `local_file` reads from `./docs` and `./output` and writes only to `./output`.
   - **Web access**: `web_search.scrape_page` only connects to public internet addresses.

3. **Output Guardrails (`sanitize_output`, `utils/redact.py`)**:
   - **Secret Masking**: Redacts API keys, Bearer tokens, private keys, and database connection strings from final responses, logs and stored run history.
   - **PII Redaction**: Masks SSNs, card numbers, emails and phone numbers in the final response.

4. **Pure Input & Output Token Tracing (`count_tokens`)**:
   - Accurately counts input tokens (`tokens_in`) and output tokens (`tokens_out`) using `tiktoken` (cl100k_base).
   - Tracks model token usage across all steps without monetary cost calculation overhead.

---


## 💻 CLI Commands Reference

Here is a full breakdown of the `crewctl` CLI utilities at your disposal:

| Command | Description | Example Usage |
| :--- | :--- | :--- |
| `crewctl run` | Executes the agent workforce declared in `agents.yaml` and `tasks.yaml`. | `crewctl run` |
| `crewctl new` | Scaffolds fresh YAML configuration templates (`it-support`, `hr-onboarding`, `data-analysis`). | `crewctl new --template it-support` |
| `crewctl index` | Indexes knowledge documents from `memory.yaml` into your vector store. | `crewctl index` |
| `crewctl history` | Displays persistent SQLite run history in a formatted terminal table. | `crewctl history` or `crewctl history --limit 10` |
| `crewctl report` | Generates a structured Markdown execution report for a run ID. | `crewctl report <run_id>` or `crewctl report <run_id> --save` |
| `crewctl audit` | Replays the execution events or logs of past runs/agent tool calls. | `crewctl audit --run-id <run_id>` or `crewctl audit --agent lead_researcher` |
| `crewctl ui` | Launches a Web UI dashboard, reachable only from this computer, to browse past runs, task status, execution logs, and token usage metrics. | `crewctl ui --port 8000` |
| `crewctl watch` | Monitor an external execution script and stream its logs. | `crewctl watch "python my_crew.py"` |
| `crewctl deploy` | Placeholder. Deployment is not implemented. | `crewctl deploy` |

---

## 📂 Project Structure

Understanding the layout of this repository helps you know where components reside:

```text
enterprise-agent/
├── config.yaml          # Global LLM settings & execution style
├── agents.yaml          # Agent definitions, goals, and backstories
├── tasks.yaml           # Concrete tasks, expectations, and dependencies
├── memory.yaml          # RAG databases & files index definitions
├── rbac.yaml            # RBAC permissions per agent role
├── cli/                 # The CLI module files powering crewctl commands (main.py, watch.py, index.py)
├── connectors/          # Pre-built enterprise connectors (Jira, SAP, Outlook, etc.)
├── memory/              # Vector database integrations and loaders
├── monitoring/          # SQLite audit DB, tracer, report_generator, dashboard, and Web UI
├── runtime/             # Orchestrator core, LLM routing, and task graphs
├── security/            # Security guardrails (guardrails.py), PII redaction, prompt injection defense, and active RBAC (rbac.py)
└── utils/               # App configuration, logging utilities, and token counting engine (cost.py)

```

---

## 🔍 Troubleshooting

Here are common issues developers and analysts face during initial setup:

*   **`ModuleNotFoundError: No module named '...'`**
    *   *Cause:* The package is not installed in the currently active virtual environment.
    *   *Fix:* Make sure you ran `source .venv/bin/activate` and then `pip install -e .` in the root of the project.
*   **`No module named 'crewai'`**
    *   *Fix:* Force install CrewAI dependency manually by running `pip install crewai`.
*   **Authentication Errors (401 or Invalid API Key)**
    *   *Cause:* The environment variables are not correctly exported.
    *   *Fix:* Export keys in the same terminal session you are running `crewctl` in, or verify they are loaded. Ensure you aren't enclosing values in spaces or unnecessary quotes.
*   **`Tool not permitted`**
    *   *Cause:* The agent is trying to execute a tool connector that is not permitted for its role in [rbac.yaml](rbac.yaml).
    *   *Fix:* Under the matching role in `rbac.yaml`, add the requested tool to the `allowed_tools` list (e.g., `- mytool.my_method`).
*   **Vector DB / ChromaDB Errors on first Run**
    *   *Cause:* The vector store hasn't been built yet.
    *   *Fix:* Run `crewctl index` first to process and index documents defined in `memory.yaml`.

---


## 🔌 Adding a Custom Connector (Tool)

You can easily extend the orchestrator with custom tools or third-party APIs. Follow these steps to build and register a new connector:

1. **Create the Connector Class:**
   Create a new Python file in the `connectors/` directory (e.g., `connectors/mytool.py`) and subclass `BaseConnector` from [connectors/base.py](connectors/base.py). Each public method in the class automatically becomes a callable tool for your agents:
   ```python
   from connectors.base import BaseConnector

   class MyToolConnector(BaseConnector):
       def my_method(self, arg1: str) -> str:
           """
           Provide a detailed docstring explaining what the tool does.
           The LLM uses this description to understand when to invoke this tool.
           """
           return f"Executed my_method with {arg1}"
   ```

2. **Register the Connector:**
   Add your new connector to `CONNECTOR_MAP` in [runtime/orchestrator.py](runtime/orchestrator.py):
   ```python
   from connectors.mytool import MyToolConnector

   CONNECTOR_MAP: Dict[str, Any] = {
       # ... existing connectors ...
       "mytool": MyToolConnector,
   }
   ```

3. **Grant RBAC Permissions:**
   Declare the tool in `rbac.yaml` under the appropriate agent role so that the security validator permits its execution:
   ```yaml
   roles:
     my_agent_role:
       allowed_tools:
         - mytool.my_method
   ```

4. **Reference in YAML Configurations:**
   Assign the tool to your agent in `agents.yaml`:
   ```yaml
   tools:
     - mytool.my_method
   ```

## 🧪 Development

```bash
uv sync --all-extras
```
```bash
uv run pytest
```

`uv.lock` pins every dependency. After changing `pyproject.toml`, run `uv lock` and refresh `requirements.txt`:
```bash
uv export --no-emit-project --no-dev --no-hashes -o requirements.txt
```

Never run ChromaDB's own server (`chroma run`) on a network: several server vulnerabilities have no fix yet. `crewctl` uses the embedded client and does not start it.

## Author

Built by [Anish Tejwani](https://anishtejwani.dev).
