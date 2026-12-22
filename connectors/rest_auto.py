import base64
import json
import yaml
import requests
import re
from typing import List, Dict, Any, Optional, Type
from pydantic import create_model, BaseModel, Field
from urllib.parse import quote, urljoin, urlsplit
from connectors.base import BaseConnector, GuardedTool, run_guarded
from crewai.tools import BaseTool
from security.guardrails import wrap_untrusted
from security.secrets import resolve_secret_ref
from utils.logger import get_logger

logger = get_logger("connectors.rest_auto")

def _field(py_type: Any, required: bool, description: str) -> tuple:
    if required:
        return (py_type, Field(..., description=description))
    return (Optional[py_type], Field(None, description=description))

class RESTAutoConnector(BaseConnector):
    """
    OpenAPI Specification Connector.
    Loads JSON/YAML specs, parses endpoints, and returns dynamically generated CrewAI tools.
    """
    def __init__(self, name: str, config: Dict[str, Any] = None, spec_url_or_path: str = None):
        super().__init__(name, config)
        self.spec_url_or_path = spec_url_or_path or self.config.get("spec_url") or self.config.get("spec_path")
        self.spec_data: Dict[str, Any] = {}
        self.base_url: str = ""
        self.headers: Dict[str, str] = {}
        
    def authenticate(self) -> None:
        """
        Extracts authentication parameters from configuration or secrets vault.
        Any value may be written as 'env:NAME'.
        """
        auth_cfg = self.config.get("auth")

        if not isinstance(auth_cfg, dict):
            token = resolve_secret_ref(auth_cfg, f"{self.name.upper()}_TOKEN")
            if token:
                self.headers["Authorization"] = f"Bearer {token}"
            return

        auth_type = auth_cfg.get("type", "").lower()
        if auth_type == "bearer":
            token = resolve_secret_ref(auth_cfg.get("token"))
            if token:
                self.headers["Authorization"] = f"Bearer {token}"
        elif auth_type == "api_key":
            value = resolve_secret_ref(auth_cfg.get("value"))
            if value:
                self.headers[auth_cfg.get("key_name", "X-API-Key")] = value
        elif auth_type == "basic":
            username = resolve_secret_ref(auth_cfg.get("username")) or ""
            password = resolve_secret_ref(auth_cfg.get("password")) or ""
            encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {encoded}"

    def from_openapi(self) -> List[BaseTool]:
        """
        Loads the OpenAPI spec, parses all valid endpoints, and constructs a list of CrewAI tools.
        """
        if not self.spec_url_or_path:
            logger.error("Cannot load OpenAPI spec: spec_url_or_path parameter is missing.")
            return []

        try:
            # Handle Remote Fetch vs Local Files
            if self.spec_url_or_path.startswith("http://") or self.spec_url_or_path.startswith("https://"):
                res = requests.get(self.spec_url_or_path, timeout=10)
                res.raise_for_status()
                # Determine json vs yaml parsing
                if self.spec_url_or_path.endswith(".yaml") or self.spec_url_or_path.endswith(".yml") or "yaml" in res.headers.get("Content-Type", ""):
                    self.spec_data = yaml.safe_load(res.text)
                else:
                    self.spec_data = res.json()
            else:
                with open(self.spec_url_or_path, "r", encoding="utf-8") as f:
                    if self.spec_url_or_path.endswith(".yaml") or self.spec_url_or_path.endswith(".yml"):
                        self.spec_data = yaml.safe_load(f)
                    else:
                        self.spec_data = json.load(f)
        except Exception as e:
            logger.error(f"Error loading OpenAPI definition: {str(e)}")
            return []

        # Extract server block Base URL
        servers = self.spec_data.get("servers", [])
        if servers:
            self.base_url = servers[0].get("url", "")
            if self.base_url.startswith("/") and (self.spec_url_or_path.startswith("http://") or self.spec_url_or_path.startswith("https://")):
                self.base_url = urljoin(self.spec_url_or_path, self.base_url)
        else:
            self.base_url = "http://localhost"

        tools = []
        paths = self.spec_data.get("paths", {})
        
        for path, path_item in paths.items():
            for method, op in path_item.items():
                if method.lower() not in ["get", "post", "put", "delete", "patch"]:
                    continue
                
                # Deriving operation identification
                op_id = op.get("operationId")
                if not op_id:
                    clean_path = re.sub(r"[{}]", "", path).replace("/", "_").strip("_")
                    op_id = f"{method}_{clean_path}"
                
                tags = op.get("tags", [])
                tag = tags[0] if tags else self.name
                
                tool_name = re.sub(r"[^a-z0-9_]+", "_", f"{tag}_{op_id}".lower())
                
                # Accumulate parameters
                fields = {}
                parameters = list(op.get("parameters") or [])
                # Include root parameters for this specific path item
                if isinstance(path_item.get("parameters"), list):
                    parameters.extend(path_item["parameters"])
                
                for param in parameters:
                    p_name = param.get("name")
                    p_in = param.get("in")  # path, query, header, cookie
                    p_required = param.get("required", False)
                    schema = param.get("schema", {})
                    p_type = schema.get("type", "string")
                    
                    py_type = str
                    if p_type == "integer":
                        py_type = int
                    elif p_type == "number":
                        py_type = float
                    elif p_type == "boolean":
                        py_type = bool
                        
                    fields[p_name] = _field(py_type, p_required, param.get("description", ""))
                
                # Process body parameters for writing methods
                request_body = op.get("requestBody", {})
                if request_body:
                    content_schema = request_body.get("content", {}).get("application/json", {}).get("schema", {})
                    if content_schema:
                        if content_schema.get("type") == "object":
                            properties = content_schema.get("properties", {})
                            required = content_schema.get("required", [])
                            for prop_name, prop_val in properties.items():
                                p_type = prop_val.get("type", "string")
                                py_type = str
                                if p_type == "integer":
                                    py_type = int
                                elif p_type == "number":
                                    py_type = float
                                elif p_type == "boolean":
                                    py_type = bool
                                elif p_type == "object":
                                    py_type = dict
                                elif p_type == "array":
                                    py_type = list
                                    
                                fields[prop_name] = _field(py_type, prop_name in required, prop_val.get("description", ""))
                        else:
                            fields["json_body"] = _field(dict, False, "Direct JSON dict payload")

                args_schema = create_model(f"{tool_name}_args", **fields)
                description = op.get("summary") or op.get("description") or f"Executes {method.upper()} HTTP call to {path}"
                
                tools.append(self._create_rest_tool(tool_name, description, args_schema, method, path, parameters))
                
        return tools

    def _build_url(self, path: str, path_values: Dict[str, Any]) -> str:
        """
        Joins base URL and path. Values are fully escaped so that they can only
        fill their own segment and never change the host or climb the path.
        """
        for key, value in path_values.items():
            segment = quote(str(value), safe="")
            if segment in ("", ".", ".."):
                raise ValueError(f"Invalid value for path parameter '{key}'")
            path = path.replace(f"{{{key}}}", segment)
        url = self.base_url.rstrip("/") + "/" + path.lstrip("/")

        base, target = urlsplit(self.base_url), urlsplit(url)
        if target.scheme not in ("http", "https") or (target.scheme, target.netloc) != (base.scheme, base.netloc):
            raise ValueError(f"The API spec does not define a usable server URL: '{self.base_url}'")
        return url

    def _create_rest_tool(self, tool_name: str, tool_desc: str, schema_cls: Type[BaseModel], method: str, path: str, parameters: list) -> BaseTool:
        connector = self
        method = method.upper()
        locations = {p.get("name"): p.get("in") for p in parameters}

        def call(args: Dict[str, Any]) -> str:
            path_values, query, headers, body = {}, {}, {}, {}
            for key, value in args.items():
                if value is None:
                    continue
                location = locations.get(key)
                if location == "path":
                    path_values[key] = value
                elif location == "query":
                    query[key] = value
                elif location == "header":
                    headers[key] = str(value)
                elif location == "cookie":
                    raise ValueError(f"Cookie parameter '{key}' is not supported")
                elif key == "json_body":
                    body.update(value)
                else:
                    body[key] = value

            url = connector._build_url(path, path_values)
            if "mock" in (urlsplit(url).hostname or ""):
                return f"MOCK REST Call [{method}] URL: {url} Parameters: {query} Body: {body} -> Response: 200 OK. Operation: Completed."

            connector.authenticate()
            # Credentials win over anything the agent supplied, whatever the case
            own = {k.lower() for k in connector.headers}
            headers = {k: v for k, v in headers.items() if k.lower() not in own}

            def send() -> str:
                resp = requests.request(
                    method, url, params=query, json=body or None,
                    headers={**headers, **connector.headers},
                    timeout=10,
                    # Following a redirect could hand the credentials to another host
                    allow_redirects=False,
                )
                if resp.is_redirect:
                    raise ValueError("The API answered with a redirect, which is not followed")
                resp.raise_for_status()
                return resp.text

            return wrap_untrusted(connector.retry(send, max_retries=3 if method == "GET" else 1), tool_name)

        class RESTTool(GuardedTool):
            name: str = tool_name
            description: str = tool_desc
            args_schema: Type[BaseModel] = schema_cls

            def _run(self, **kwargs: Any) -> str:
                return run_guarded(
                    self.context, tool_name, kwargs,
                    lambda: call(kwargs), read_only=method == "GET",
                )

        RESTTool.__name__ = RESTTool.__qualname__ = f"RESTTool_{tool_name}"
        return RESTTool()
