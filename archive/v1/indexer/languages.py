from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

CONFIG_VERSION = "1"


@dataclass(frozen=True, slots=True)
class LanguageConfig:
    name: str
    grammar: str
    extensions: tuple[str, ...]
    tier: str
    function_types: tuple[str, ...] = ()
    class_types: tuple[str, ...] = ()
    import_types: tuple[str, ...] = ()
    call_types: tuple[str, ...] = ()
    function_name_strategy: str = "field:name"
    callee_strategy: str = "callee_field:function"
    import_strategy: str = "generic_text"
    binding_function_types: tuple[str, ...] = ()
    ignore_callee_names: frozenset[str] = frozenset()
    identifier_types: tuple[str, ...] = ("identifier",)
    member_types: tuple[str, ...] = ()
    member_field: str = "property"
    receiver_field: str = "object"
    body_field: str = "body"


TEXT_LANGUAGE = LanguageConfig(
    name="text",
    grammar="",
    extensions=(),
    tier="file",
)

JS_IGNORE = frozenset(
    {
        "require",
        "console",
        "log",
        "warn",
        "error",
        "parseInt",
        "parseFloat",
        "String",
        "Number",
        "Boolean",
        "Array",
        "Object",
        "JSON",
        "Promise",
        "setTimeout",
        "setInterval",
        "clearTimeout",
        "clearInterval",
    }
)


def _js_config(name: str, grammar: str, extensions: tuple[str, ...]) -> LanguageConfig:
    return LanguageConfig(
        name=name,
        grammar=grammar,
        extensions=extensions,
        tier="full",
        function_types=(
            "function_declaration",
            "generator_function_declaration",
            "method_definition",
        ),
        class_types=("class_declaration",),
        import_types=("import_statement", "export_statement"),
        call_types=("call_expression", "new_expression"),
        function_name_strategy="field:name",
        callee_strategy="callee_field:function",
        import_strategy="js_import",
        binding_function_types=("variable_declarator", "assignment_expression"),
        ignore_callee_names=JS_IGNORE,
        identifier_types=(
            "identifier",
            "property_identifier",
            "private_property_identifier",
        ),
        member_types=("member_expression",),
        member_field="property",
        receiver_field="object",
        body_field="body",
    )


LANGUAGE_CONFIGS: dict[str, LanguageConfig] = {
    "python": LanguageConfig(
        name="python",
        grammar="python",
        extensions=(".py", ".pyi"),
        tier="full",
        function_types=("function_definition",),
        class_types=("class_definition",),
        import_types=("import_statement", "import_from_statement"),
        call_types=("call",),
        function_name_strategy="field:name",
        callee_strategy="callee_field:function",
        import_strategy="python_import",
        ignore_callee_names=frozenset(
            {
                "print",
                "len",
                "range",
                "str",
                "int",
                "float",
                "bool",
                "list",
                "dict",
                "set",
                "tuple",
                "type",
                "isinstance",
                "issubclass",
                "hasattr",
                "getattr",
                "setattr",
                "enumerate",
                "zip",
                "sorted",
                "reversed",
                "min",
                "max",
                "sum",
                "any",
                "all",
                "abs",
                "round",
                "repr",
                "id",
                "super",
            }
        ),
        identifier_types=("identifier",),
        member_types=("attribute",),
        member_field="attribute",
        receiver_field="object",
        body_field="body",
    ),
    "javascript": _js_config(
        "javascript",
        "javascript",
        (".js", ".mjs", ".cjs", ".jsx"),
    ),
    "typescript": _js_config(
        "typescript",
        "typescript",
        (".ts", ".mts", ".cts"),
    ),
    "tsx": _js_config(
        "tsx",
        "tsx",
        (".tsx",),
    ),
    "java": LanguageConfig(
        name="java",
        grammar="java",
        extensions=(".java",),
        tier="full",
        function_types=("method_declaration", "constructor_declaration"),
        class_types=(
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        ),
        import_types=("import_declaration",),
        call_types=("method_invocation", "object_creation_expression"),
        function_name_strategy="field:name",
        callee_strategy="java_call",
        import_strategy="java_import",
        ignore_callee_names=frozenset(
            {"println", "printf", "toString", "equals", "hashCode", "valueOf", "format"}
        ),
        identifier_types=("identifier", "type_identifier"),
        member_types=("field_access", "scoped_type_identifier"),
        member_field="field",
        receiver_field="object",
        body_field="body",
    ),
    "go": LanguageConfig(
        name="go",
        grammar="go",
        extensions=(".go",),
        tier="full",
        function_types=("function_declaration", "method_declaration"),
        class_types=(),
        import_types=("import_spec",),
        call_types=("call_expression",),
        function_name_strategy="go_method",
        callee_strategy="callee_field:function",
        import_strategy="go_import",
        ignore_callee_names=frozenset(
            {
                "len",
                "cap",
                "make",
                "new",
                "append",
                "copy",
                "close",
                "delete",
                "panic",
                "recover",
                "print",
                "println",
            }
        ),
        identifier_types=("identifier", "field_identifier"),
        member_types=("selector_expression",),
        member_field="field",
        receiver_field="operand",
        body_field="body",
    ),
    "cpp": LanguageConfig(
        name="cpp",
        grammar="cpp",
        extensions=(".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".h"),
        tier="full",
        function_types=("function_definition",),
        class_types=("class_specifier", "struct_specifier", "namespace_definition"),
        import_types=("preproc_include",),
        call_types=("call_expression",),
        function_name_strategy="cpp_declarator",
        callee_strategy="cpp_call",
        import_strategy="c_include",
        ignore_callee_names=frozenset(
            {"printf", "fprintf", "sprintf", "malloc", "calloc", "free", "sizeof", "move", "forward"}
        ),
        identifier_types=("identifier", "field_identifier", "destructor_name", "operator_name"),
        member_types=("field_expression", "qualified_identifier"),
        member_field="field",
        receiver_field="argument",
        body_field="body",
    ),
    "rust": LanguageConfig(
        name="rust",
        grammar="rust",
        extensions=(".rs",),
        tier="full",
        function_types=("function_item",),
        class_types=("impl_item", "trait_item", "mod_item"),
        import_types=("use_declaration",),
        call_types=("call_expression",),
        function_name_strategy="field:name",
        callee_strategy="rust_call",
        import_strategy="rust_use",
        ignore_callee_names=frozenset(
            {"clone", "unwrap", "expect", "into", "from", "to_string", "as_str", "len", "is_empty"}
        ),
        identifier_types=("identifier", "field_identifier"),
        member_types=("field_expression", "scoped_identifier"),
        member_field="field",
        receiver_field="value",
        body_field="body",
    ),
    "c": LanguageConfig(
        name="c",
        grammar="c",
        extensions=(".c",),
        tier="defs",
        function_types=("function_definition",),
        class_types=("struct_specifier",),
        import_types=("preproc_include",),
        call_types=("call_expression",),
        function_name_strategy="cpp_declarator",
        callee_strategy="callee_field:function",
        import_strategy="c_include",
        ignore_callee_names=frozenset({"printf", "fprintf", "malloc", "calloc", "free", "sizeof"}),
        identifier_types=("identifier", "field_identifier"),
        member_types=("field_expression",),
        member_field="field",
        receiver_field="argument",
        body_field="body",
    ),
    "csharp": LanguageConfig(
        name="csharp",
        grammar="csharp",
        extensions=(".cs",),
        tier="defs",
        function_types=("method_declaration", "constructor_declaration", "local_function_statement"),
        class_types=("class_declaration", "interface_declaration", "struct_declaration", "record_declaration"),
        import_types=("using_directive",),
        call_types=("invocation_expression", "object_creation_expression"),
        function_name_strategy="field:name",
        callee_strategy="callee_field:function",
        import_strategy="generic_text",
        ignore_callee_names=frozenset({"ToString", "Equals", "GetHashCode", "WriteLine"}),
        identifier_types=("identifier", "generic_name"),
        member_types=("member_access_expression",),
        member_field="name",
        receiver_field="expression",
        body_field="body",
    ),
    "php": LanguageConfig(
        name="php",
        grammar="php",
        extensions=(".php",),
        tier="defs",
        function_types=("function_definition", "method_declaration"),
        class_types=("class_declaration", "interface_declaration", "trait_declaration"),
        import_types=("namespace_use_declaration",),
        call_types=(
            "function_call_expression",
            "member_call_expression",
            "scoped_call_expression",
            "object_creation_expression",
        ),
        function_name_strategy="field:name",
        callee_strategy="callee_field:function",
        import_strategy="generic_text",
        ignore_callee_names=frozenset({"count", "strlen", "array_map", "isset", "empty"}),
        identifier_types=("name", "qualified_name"),
        member_types=(),
        body_field="body",
    ),
    "ruby": LanguageConfig(
        name="ruby",
        grammar="ruby",
        extensions=(".rb",),
        tier="defs",
        function_types=("method", "singleton_method"),
        class_types=("class", "module"),
        import_types=(),
        call_types=("call",),
        function_name_strategy="field:name",
        callee_strategy="callee_field:method",
        import_strategy="generic_text",
        ignore_callee_names=frozenset({"puts", "p", "print", "require", "require_relative", "raise"}),
        identifier_types=("identifier", "constant"),
        member_types=(),
        receiver_field="receiver",
        body_field="body",
    ),
    "swift": LanguageConfig(
        name="swift",
        grammar="swift",
        extensions=(".swift",),
        tier="defs",
        function_types=("function_declaration", "init_declaration"),
        class_types=("class_declaration", "protocol_declaration"),
        import_types=("import_declaration",),
        call_types=("call_expression",),
        function_name_strategy="field:name",
        callee_strategy="first_child_call",
        import_strategy="generic_text",
        ignore_callee_names=frozenset({"print", "debugPrint", "fatalError"}),
        identifier_types=("simple_identifier",),
        member_types=("navigation_expression",),
        body_field="body",
    ),
    "kotlin": LanguageConfig(
        name="kotlin",
        grammar="kotlin",
        extensions=(".kt", ".kts"),
        tier="defs",
        function_types=("function_declaration", "secondary_constructor"),
        class_types=("class_declaration", "object_declaration"),
        import_types=("import_header",),
        call_types=("call_expression",),
        function_name_strategy="first_identifier",
        callee_strategy="first_child_call",
        import_strategy="generic_text",
        ignore_callee_names=frozenset({"println", "print", "listOf", "mapOf", "setOf"}),
        identifier_types=("simple_identifier", "identifier"),
        member_types=("navigation_expression",),
        body_field="body",
    ),
    "r": LanguageConfig(
        name="r",
        grammar="r",
        extensions=(".r", ".R"),
        tier="file", identifier_types=(),
    ),
    "sql": LanguageConfig(
        name="sql",
        grammar="sql",
        extensions=(".sql",),
        tier="file", identifier_types=(),
    ),
    "html": LanguageConfig(
        name="html",
        grammar="html",
        extensions=(".html", ".htm"),
        tier="file", identifier_types=(),
    ),
    "css": LanguageConfig(
        name="css",
        grammar="css",
        extensions=(".css",),
        tier="file", identifier_types=(),
    ),
}


def _build_extension_map() -> dict[str, LanguageConfig]:
    mapping: dict[str, LanguageConfig] = {}
    for cfg in LANGUAGE_CONFIGS.values():
        for ext in cfg.extensions:
            mapping[ext.lower()] = cfg
    return mapping


EXTENSION_MAP: dict[str, LanguageConfig] = _build_extension_map()


def language_for_path(path: str | Path) -> LanguageConfig | None:
    suffix = Path(path).suffix.lower()
    if not suffix:
        return None
    return EXTENSION_MAP.get(suffix)
