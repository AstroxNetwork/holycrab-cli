"""Additional source-contract checks for server-owned material validation."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

SERVER = "server/user/src/main/java/com/astrox/seedance/user/"
SOURCE_FILES = tuple(SERVER + name for name in (
    "api/ApiResult.java", "api/AssetValidationError.java", "api/GlobalExceptionHandler.java",
    "serialization/AssetSerializer.java", "vo/AssetVO.java", "vo/MulerouterGenerationRequest.java",
    "service/MulerouterGenerationRequestValidator.java", "service/TaskAssetValidator.java",
    "service/AssetRuleValidator.java", "service/TaskAssetResolver.java", "service/TaskAssetParameterValidator.java",
    "service/SeedanceGenerationRequestValidator.java",
    "service/UserAssetService.java", "controller/UserAssetController.java",
)) + ("client/user-front/src/config/wan3Models.ts",)
BERRY = {"berry-1.0", "berry-1.0-pro", "berry-1.0-turbo", "berry-1.0-pro-turbo"}
ERROR_FIELDS = ("code", "scope", "assetId", "assetIds", "role", "requestPath", "field", "actual", "rule", "message", "retryable")
METADATA_FIELDS = ("duration", "mediaFormat", "metadataStatus", "metadataErrorCode", "metadataUpdatedAt",
                   "width", "height", "sizeBytes", "frameRate", "videoCodec", "audioCodec")


# Independently audited source/description pair. These are deliberately conservative:
# ANY source-rule change requires re-audit, not automatic acceptance of a changed bound.
# This gate does not execute a second copy of the server's material policy.
AUDITED_RULE_SOURCES = {'server/common/src/main/java/com/astrox/seedance/common/integration/ark/SeedanceService.java': ['e64cd71db409cbf518f830a7157be7ff92135e804d25147f57600c187102114c', '632e3ddd12fba8543e332df5d25883f0f276fd25fad69cbca5ebf587b58ab8c4'], 'server/user/src/main/java/com/astrox/seedance/user/config/SeedanceCreditProperties.java': ['21b789600fd4ceeee926b573a270143c7343c050d40b8edc3fe25fc8a313b0c3', '1ef482c2e0bdd2abe4c17b5601a7255cf51cae8b4ab60f94e8a60311772e7a14', 'ce97a226c1f44f7bf03114f85633df06b2f1fdee77546fc25418b16b1bcc7e60'], 'server/user/src/main/java/com/astrox/seedance/user/controller/UserTaskController.java': ['8322d0e438cb034d95a29d13551f7f773d2fd95fc46408ebeb706a5ebe0f34b6', '49bd796d3fbd276bd3157d5eb4b4e658acb218fe36821a2a60234281d20123ca', 'bef4d240e650fd3933ff9cf67d1c0771e7f7bdfc6ba35d61d49ea2263bf90f2f', '4af62e74cffa01b7084654b1822ea858df827b122204806452b6f1b5a4445905', 'e60c19a51d5e1567e01c874c0ea52eab7f089a0da444441537d8e12b166e0da0', 'a77e07aa5d2b16475d905fc1d458dfb16f4852f25a79bb9664f5a7c48170a318', 'ec816edd71573708a94ed9d2ec5e0f3c11279a1e2e86afcc1a09d550d9dfe904'], 'server/user/src/main/java/com/astrox/seedance/user/service/AssetRuleValidator.java': '7d44d4e8be33ea663f65240dadcaf61ba88f9565837603a937f6cd5c6ba65178', 'server/user/src/main/java/com/astrox/seedance/user/service/DraftFinalGenerationService.java': ['4368e6ff1a8ef9447a7e22202b7cd1ae9a8765f03b5c1059d99e0ebaabd3a699', '4fc7433947929d96ca3afcb0e30f6aab14fb2d7893236ab496de86e09b4a233d', '9c39b4c32ed0e12e777abe6eb7b2b88693025f58f48163e6845fd50be8d70974'], 'server/user/src/main/java/com/astrox/seedance/user/service/KlingAssetValidator.java': ['54555357cb2acc9cfc0a1d86368c237bf9b20bfb018f1e026853eab56ce8009a', '94186c786ba9b03d27b5107c7d38a6e5b4f012b75e32f947f7f36f956a227c3f'], 'server/user/src/main/java/com/astrox/seedance/user/service/KlingGenerationRequestValidator.java': '4ebcfce89a4b191d8b0d5096f4d416917be718d8797c4b47644ee3f51b85c983', 'server/user/src/main/java/com/astrox/seedance/user/service/MinimaxImageRequestValidator.java': '01b1c6baf83ba28cedd65951cf2d83d2a62395cb4126502498208cb851901015', 'server/user/src/main/java/com/astrox/seedance/user/service/SeedanceGenerationRequestValidator.java': ['356348b3454834e1eb58e747be6b72937537b3491c0e9aa5c8886487e77385eb', 'd9785ddce9885adf6d9ba4ccb0e59b6e315dc2e638f8141429553d6fa300e45b', '63100c57dfc4a272dc6defadb9d4e22d2de4b1423c082a6ebad3f8b7177f7300', 'e352f09b8d37a4d2e56272c5cc6db89e97a7d3e502c2030633e150add00f60fe'], 'server/user/src/main/java/com/astrox/seedance/user/service/TaskAssetParameterValidator.java': ['69e7dceea793fd0117ff90a792fd5e2f19bf9832fde2dea85222c111d7ddf7de', '3279339e5acc017b1a929f8ac632b5b329e171bb533b13ccd0491a23c3eff46b'], 'server/user/src/main/java/com/astrox/seedance/user/service/TaskAssetResolver.java': ['8fe0bcf751af9504eab114ae164b5363554d59833270916639bcd99940f41adf', 'dc5443131bddf9162bd85898489a1bdaff26ced153d6ce24260f527836f679dd', 'aa2dae89c8423bd54c412493478afad65422ca6d0b297ed716bb7f3a849a0853'], 'server/user/src/main/java/com/astrox/seedance/user/service/TaskAssetValidator.java': '5ac63dbb83d8d4ed647dc2ea1dfa629787c001669e3bb7d1a053505c1ac3dcef', 'server/user/src/main/java/com/astrox/seedance/user/service/UserTaskService.java': ['04b8aee0a83fdc00b25cd54112b4dbc91217f3bd7b1e64916e6f5b439176801e', '0602f957d4f045f27b9d789ea98aaf2237874269a6365bcf4074778db2ccd12e', '8aeb35af327155f3a7080e740407697e8752ccf58792bb019a8ab66e0c29b727', 'b39dd145bfadc1b481df8934b37f80d25998978985fa25be5cea12c8533cbf96', '79bbfbfa5bddcccc5834fd5a2a9a912e637692cf1c442621918430a7d2777e8b', '81592b651d7f98d853f68e7456b38ab7c92a626f72c161265c714fb500d9299a', 'f325a6ee7f7798721234b147a9edbb05c93bd2dad0ee8c4f36300200c3145838'], 'server/user/src/main/resources/application.yml': ['920fc07165acbafdfe9dd658dec9a29738d1202aef2ab2e45c9d06a499c4c92a', '2b6afe7dd395247078057b79095dedb87fdb00080811509c51326ef2a704ff2f', '5580919b50054d60cbea058812763e4ccf8e1bd2a44069a80afde39e62422614', 'c39111e67b1cd78f7dfced751e2136a67cb3b62f0c5bec854df3182ea0a20b30', 'a50e3f81bd94410da1973b312b28b2eed4a89dc527ca1a6662e96756710549e5', 'ed4245e01489bcc9baafdbb36bd1f985f7acc66331c9d5cd16aaf0d94b5bd8fd', 'dc3caec3dd1e92e3e4befb23a077d53f14f80f1ee9ceb08541c45c6443e7cbe6', 'fded676f5a8ee2ed4941f6b85ad117d22d6ab0dab844a6c76e24d89ef67a386f'], 'server/user/src/main/java/com/astrox/seedance/user/service/KlingImageRequestValidator.java': '480ac04f700ea8ec3e20922b50e2a68bdaed9afc5975723dd68fb6e69a999f8b', 'server/user/src/main/java/com/astrox/seedance/user/service/KlingImageTaskService.java': ['5d093fb5d827d83c65ab8288644bc730a26aa9a584210b7239601a19520a50e3', '4c7f4dd2d26c7573ed11983f261f97b834cfac60d5c8662ae962fd4cfa4b99a9'], 'server/user/src/main/java/com/astrox/seedance/user/serialization/TaskSerializer.java': ['af01a4cfc2c18adc2408c2331c81169929984e8457301eab05291d9050f0aad5', 'da48f941acce4ce8326ba74d035c115f6d84405958f49b9038f56a535b902b40', 'fb7c917fb912090a5bef8b608ca73dbf9c1c1f807153a832ec940cd33dc7fc68', '22f2ab02563d7b5164372c5ad99b9cc3e8a5757b4be75b5f1353491b73d0b805'], 'server/user/src/main/java/com/astrox/seedance/user/service/HappyWanTaskService.java': '33084b525b99304ce829f817fd8f18cca053abeb932ae8897d280edb6414d66b', 'server/user/src/main/java/com/astrox/seedance/user/vo/HappyWanGenerationRequest.java': '040e9b1b1d238aeb6330d3527e95638b6a716495bf4cb6f1e305a638e0da10d1'}
AUDITED_RULE_SOURCES.update({
    SERVER + "service/SandTaskService.java": "ed26f9af7f56aaad5ef5e78adce305a0d4e051068b62046c557cd87707c9f23a",
    SERVER + "service/SandGenerationRequestValidator.java": "659ba48821677c97988577f3b6ce3fff54af973b305a89b7a1169159014ec695",
    SERVER + "vo/SandGenerationRequest.java": "ae16f7c566f49dab90dbaa663697342aa7588e4c54ac801b7b261c8529fd5659",
    SERVER + "vo/SandGenerationReference.java": "5ad6fd0278b39dc7c5fa2b6eca64a2d996ffef6174722f74a8228c4530446499",
})

# fdf4e11c: model routing, asset IDs, transfer state and duration-based settlement.
AUDITED_RULE_SOURCES.update({
    SERVER + "config/SeedanceCreditProperties.java": "7334021abf021ad2ac1b3a59c47ec02d9ffde14fb0019275fde8f13a00bbe5d3",
    SERVER + "controller/UserTaskController.java": "77eec173f2160fdfb30c6600e53de41e7e2fec56981bf8914586815303dcb6d6",
    SERVER + "service/DraftFinalGenerationService.java": "cea7594c378d193fe51a62ebb2445753610782c2f8363e6491ef9faf1baaa6a1",
    SERVER + "service/UserTaskService.java": "c259811a9ce71504a5381622177f13ae2b00eb3b4f6b2de660b9ad00007cb7ec",
    "server/user/src/main/resources/application.yml": "c470d8441efb9749c8252b1ac7df87d33cedcb43b6a7a95d9f533fec11e10dbb",
    SERVER + "service/KlingImageTaskService.java": "255720fc98285358e7976c5fec4fa9794a8075eb36d60415a42b6abefb066f39",
    SERVER + "serialization/TaskSerializer.java": "d4da7e07b6be9ac13fcfb9e1c0f5f1a80575cffdd9a5359f86cc192a7ba6a071",
    SERVER + "service/HappyWanTaskService.java": "2c74a7b1e65f725cc7fd321b41e097b6bfa0c5d75bceb8362e3e316954e937c9",
    SERVER + "service/SandTaskService.java": "74edbd42e535111499789c19520b8435499d7144f731c637fb10f60718015e0b",
    SERVER + "service/MioRouterTaskService.java": "f89e28f577807c2607768249625252515dd63b541ad66b45a4e185aa6c75f12c",
    SERVER + "vo/MioRouterGenerationRequest.java": "b9f8d69b0857dfbc01e97535dae155b238a7cfe868c4857879ad6b587074e007",
    SERVER + "serialization/PublicTaskModel.java": "607c801e2237fd17c12882d3c7e50d430ad1b8fec08407ddf3b6344813105afe",
    SERVER + "support/TaskTimeQuery.java": "15cb6ce52752932d8b0dc4870043e6700a9d6872269a82b93d93a30093b1104c",
    SERVER + "service/SeedAudio15Pricing.java": "c3cb79b0c8a4a6534e31beca0b8e3323632097a9b58950dffd0cfd9c27a0e8f6",
})

# 6e825c92: Seedance 2.6, MiniMax (Olares), H3 Upscale, per-account model_capabilities, DB pricing and task mode projection.
AUDITED_RULE_SOURCES.update({
    SERVER + "config/SeedanceCreditProperties.java": "f7f694cb237e5d843ec01574c492e87e24335f54a424f7f73dec74a00e54159f",
    SERVER + "controller/UserTaskController.java": "3e45b25f1963aea944d07b96994702c1316deac37588de9ef4afe3f222d209dd",
    SERVER + "service/AssetRuleValidator.java": "5b2712a5b1504a6c0633d97db738578e15eab3e82ca36f4911587917eed85f92",
    SERVER + "service/DraftFinalGenerationService.java": "f03e5304c5ae625290ad08b87adc3a5d8eafe88782e5f92b4bd6e186f72b0b6a",
    SERVER + "service/SeedanceGenerationRequestValidator.java": "11f03f13381cad7aa652149d72f2bb7b7fc63b56433f42a24224fdde339eaa96",
    SERVER + "service/TaskAssetValidator.java": "606139ff8175bd1c923049288cf329ccc9214b678cf45d68fadd5aa5c6641a9e",
    SERVER + "service/UserTaskService.java": "f0f1efd00144c3a0ca7f87e00599304506be090c1babe066d2aa09c01459399b",
    "server/user/src/main/resources/application.yml": "d45689cb09b61cd15df85db588622a09b2298f2c6f6a6f3b677d063e26953916",
    SERVER + "service/KlingImageTaskService.java": "1a2003c1afb75f7023461351ae96dbf72843905c1ec0f1ea79c21f05265d085d",
    SERVER + "serialization/TaskSerializer.java": "d9846123b270f9ef0a3a74313adab3571d146654fb6a36950a0bfa68df8ae185",
    SERVER + "service/HappyWanTaskService.java": "a1904f261bc5dc8cc8a640cb6ba44d5c20b2cd258933fb996bf5f80057f30ad9",
    SERVER + "service/SandTaskService.java": "20fe2dc5c6b437790f335647ea24fc25e6da0c3ff8993330c4a8cf69924c126c",
    SERVER + "service/MioRouterTaskService.java": "9119f85a83c5491976b4c42775528cefe9d1e3cde5e784a0080f7fc4bcda5c9d",
    SERVER + "service/SeedAudio15Pricing.java": "2a172d0f9d545e7586e81f26f8a4eb446ba35a546299c62a22b91846917716df",
})

# aa703630: Seedance 2.6 Flash backend support and MiniMax (Olares) duration fix.
AUDITED_RULE_SOURCES.update({
    SERVER + "controller/UserTaskController.java": "b29d5a04d06d59ba83375c931cb0c39dbde64398c13c9a9f1c5510c4e3d9b85d",
    SERVER + "serialization/TaskSerializer.java": "3efe4c8e669354076fb0b51bafcb6b1b0b2b078a6f68770faafc17de5d4edd8f",
    SERVER + "service/AssetRuleValidator.java": "4458da975fef7c81d483c793ea0c3b2617d2416909ba3503adc5d052e27f18b9",
    SERVER + "service/SeedanceGenerationRequestValidator.java": "ef5a2e4d12a991c6f22397f02ba783c74f4eea6afd0ea83ed1abcd28f8baeb63",
    SERVER + "service/TaskAssetValidator.java": "963841fda7df527687ac3f8ead8d045ac42d3533ea6dc644ae74c6093635f1de",
    SERVER + "service/UserTaskService.java": "765a649676333b1b30891cdc6ae5e9894a28e6227bbb2b41801267a732703863",
})

AUDITED_DESCRIPTION_SHA256 = "314a66493345af29c47ca7fb851e5ec475916784fb86b0c80405c7bc9d3a620e"


SOURCE_FILES = tuple(dict.fromkeys(SOURCE_FILES + tuple(AUDITED_RULE_SOURCES)))


def wan_model_aliases(source: str) -> dict[str, str]:
    mapping = re.search(r'WAN_IDS\s*=\s*Map\.of\(([^;]+)\);', source)
    return dict(re.findall(r'"([^"]+)",\s*"([^"]+)"', mapping[1])) if mapping else {}


def validate_audited_material_pair(root: Path, manifest: dict) -> list[str]:
    errors = []
    for name, expected in AUDITED_RULE_SOURCES.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() not in ([expected] if isinstance(expected, str) else expected):
            errors.append("Material contract drift: audited rule source changed: " + name)
    facts = {row["id"]: {key: row[key] for key in ("materialRules", "referenceLimits", "rules") if key in row}
             for group in ("videoModels", "imageModels", "audioModels") for row in manifest[group]}
    actual = hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if actual != AUDITED_DESCRIPTION_SHA256:
        errors.append("Material contract drift: audited CLI material descriptions changed")
    return errors


def validate_material_contract(root: Path, cli_root: Path, manifest: dict) -> list[str]:
    errors = validate_audited_material_pair(root, manifest)
    def require(text, pattern, label):
        if re.search(pattern, text, re.S | re.M) is None:
            errors.append("Material contract drift: " + label)
    sources = {name: (root / name).read_text(encoding="utf-8") for name in SOURCE_FILES}
    def server(name): return sources[SERVER + name]
    record = server("api/AssetValidationError.java")
    for field in ERROR_FIELDS:
        require(record, r"\b" + field + r"\b", "error field " + field)
    require(server("api/ApiResult.java"), r"List<AssetValidationError>\s+errors", "errors array")
    require(server("api/GlobalExceptionHandler.java"), r"setErrors\(ex.getErrors\(\)\)", "error array serialization")
    for field in METADATA_FIELDS:
        suffix = field[0].upper() + field[1:]
        require(server("vo/AssetVO.java"), r"\b" + field + r"\s*;", "asset field " + field)
        require(server("serialization/AssetSerializer.java"), r"set" + suffix + r"\(row.get" + suffix + r"\(\)\)", "metadata projection " + field)
    require(server("controller/UserAssetController.java"), r'@PostMapping\("/\{uniqId:[^"\n]+\}/metadata/retry"\)', "metadata retry endpoint")
    require(server("service/UserAssetService.java"), r"validateDurationForAssetType[\s\S]*?图片素材不需要 duration_seconds", "upload argument boundary")
    require(server("service/TaskAssetValidator.java"), r'if\s*\(!"READY".equals\(a.getMetadataStatus\(\)\)\)\s*return errors', "optional metadata policy")
    require(server("service/TaskAssetParameterValidator.java"), r"useIds\s*\?\s*ids\s*:\s*urls", "image ID precedence")
    require(server("service/TaskAssetParameterValidator.java"), r'item.get\("assetId"\)', "audio material IDs")
    require(server("service/TaskAssetParameterValidator.java"), r'item.get\("type"\)', "audio material type")
    for field in ("imageAssetIds", "imageUrls"):
        require(server("service/SeedanceGenerationRequestValidator.java"), r'body.get\("' + field + r'"\)', "image field " + field)
    for field in ("audio_url", "image_url"):
        require(server("service/SeedanceGenerationRequestValidator.java"), r'entry.get\("' + field + r'"\)', "audio field " + field)

    berry = server("service/MulerouterGenerationRequestValidator.java")
    models = re.search(r'List.of\(([^;]+?)\).contains\(request.getModel\(\)\)', berry, re.S)
    if not models or set(re.findall(r'"([^"]+)"', models.group(1))) != BERRY:
        errors.append("Material contract drift: Berry models")
    for pattern, label in (
        (r'getDuration\(\)\s*<\s*2\s*\|\|\s*request.getDuration\(\)\s*>\s*30', "Berry duration"),
        (r'WAN3_PROMPT_MAX_CHARACTERS\s*=\s*20_000', "Berry prompt limit"),
        (r'getPrompt\(\).length\(\)\s*>\s*WAN3_PROMPT_MAX_CHARACTERS', "Berry UTF-16 prompt limit usage"),
        (r'pro\s*\?\s*List.of\("1080p",\s*"2k",\s*"4k"\)\s*:\s*List.of\("480p",\s*"720p",\s*"1080p"\)', "Berry resolutions"),
        (r'List.of\("16:9",\s*"4:3",\s*"1:1",\s*"3:4",\s*"9:16",\s*"adaptive"\)', "Berry ratios"),
        (r'getSeed\(\)\s*<\s*0', "Berry seed"),
        (r'Boolean.TRUE.equals\(request.getEnableThinking\(\)\)', "Berry thinking restriction"),
        (r'Boolean.TRUE.equals\(request.getWatermark\(\)\)', "Berry watermark restriction"),
    ): require(berry, pattern, label)
    dto = server("vo/MulerouterGenerationRequest.java")
    for field, literal in (("duration", "5"), ("resolution", '"1080p"'), ("ratio", '"adaptive"'), ("audio", "true"), ("enableThinking", "false"), ("watermark", "false")):
        require(dto, r"\b" + field + r"\s*=\s*" + re.escape(literal) + r"\s*;", "Berry default " + field)
    for pattern, label in (
        (r'wan\(model\)\s*\?\s*10', "Berry image count"),
        (r'wan\(model\)\s*\?\s*5', "Berry video/audio count"),
        (r'videoSeconds.add\(BigDecimal.valueOf\(context.outputDuration\(\)\)\),\s*30', "Berry combined video/output duration"),
    ): require(server("service/TaskAssetValidator.java"), pattern, label)
    cli_models = {row["id"]: row for row in manifest["videoModels"]}
    for model_id in wan_model_aliases(server("serialization/PublicTaskModel.java")).values():
        model = cli_models.get(model_id, {})
        resolutions = {"1080p", "2k", "4k"} if "-pro" in model_id else {"480p", "720p", "1080p"}
        if set(model.get("resolutions", [])) != resolutions or model.get("durationSeconds") != {"min": 2, "max": 30}:
            errors.append("Material contract drift: CLI Berry output parameters " + model_id)
        if any(model.get("referenceLimits", {}).get(key) != count for key, count in (("images", 10), ("videos", 5), ("audio", 5))):
            errors.append("Material contract drift: CLI Berry reference description " + model_id)
    schemas = manifest["requestSchemas"]
    if "imageAssetIds" not in schemas["imageGeneration"]["properties"]:
        errors.append("Material contract drift: CLI image IDs")
    audio_fields = schemas["audioGeneration"]["properties"]["references"]["items"]["properties"]
    if not {"assetId", "type", "audio_url", "image_url"} <= set(audio_fields) or {"speaker", "audio_data", "image_data"} & set(audio_fields):
        errors.append("Material contract drift: CLI audio reference shapes")
    # Material limits remain descriptive; executable request schemas only check shape.
    def material_schema(value, path=""):
        if isinstance(value, dict):
            if path == ".happyWanVideo.properties.references":
                if value.get("maxItems") != 70 or "uniqueItems" in value:
                    errors.append("Material contract drift: HappyWan ordered reference limit")
            elif path == ".qwenImage.properties.imageAssetIds":
                if value.get("maxItems") != 3 or "uniqueItems" in value:
                    errors.append("Material contract drift: Qwen Image reference limit")
            elif any(name in path for name in ("AssetIds", "references", "imageUrls")) and {"maxItems", "uniqueItems"} & set(value):
                errors.append("Material contract drift: local material limit " + path)
            for key, child in value.items(): material_schema(child, path + "." + key)
        elif isinstance(value, list):
            for child in value: material_schema(child, path)
    material_schema(schemas)
    # Inspect the actual request boundary rather than accepting a matching token in comments.
    tree = ast.parse((cli_root / "holycrab/scripts/holycrab_runtime/generation.py").read_text(encoding="utf-8"))
    estimate = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "estimate_generation")
    calls = [node for node in ast.walk(estimate) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "send"]
    payloads = [kw.value for call in calls for kw in call.keywords if kw.arg == "payload"]
    if len(payloads) != 1 or ast.unparse(payloads[0]) != "generation_body(normalized)":
        errors.append("Material contract drift: estimate must send the normalized body for audio too")
    return errors
