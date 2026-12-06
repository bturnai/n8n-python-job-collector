"""„Csatolmanyok elokeszitese” node: az opcionális e-mail-csatolmányokból fájlokat készít.

Az e-mail-webhook {to, subject, html, attachments} alakú kérést kap, ahol az
attachments egy opcionális {filename, mimeType, content} lista. A `content` a fájl
base64-szövegként, mert egy JSON-törzs nem vihet nyers bájtokat.

Az n8n e-mail-node-ja csak „binary” adatot tud csatolni, ezért minden csatolmány
átkerül a JSON-ból az elem `binary` részébe, saját kulcs alá (att0, att1, ...).
Az e-mail-node ezeknek a kulcsoknak a listáját az `attachmentKeys` mezőből olvassa.
"""


def to_binary_entry(attachment: dict, index: int) -> dict:
    """Egy csatolmányt az n8n binary formátumára hoz.

    Parameters
    ----------
    attachment : dict
        A csatolmány: filename, mimeType (opcionális) és content (base64).
    index : int
        A csatolmány sorszáma; ebből lesz a fájlnév, ha nincs megadva.

    Returns
    -------
    dict
        Például {"filename": "cv.docx", "content": "UEsDB..."} →
        {"data": "UEsDB...", "mimeType": "application/octet-stream", "fileName": "cv.docx"}.
    """
    file_name = attachment.get("filename")
    if not file_name:
        # "attachment_<n>"
        file_name = "csatolmany_" + str(index)
    mime_type = attachment.get("mimeType")
    if not mime_type:
        # "Some binary file."
        mime_type = "application/octet-stream"
    return {"data": attachment["content"], "mimeType": mime_type, "fileName": file_name}


def main(items: list[dict]) -> list[dict]:
    """A kérések csatolmányait binary bejegyzésekké alakítja.

    Parameters
    ----------
    items : list[dict]
        A webhook kérései, n8n-elemekként.

    Returns
    -------
    list[dict]
        Kérésenként egy elem: a csatolmány nélküli törzs, az attachmentKeys
        (vesszővel elválasztott kulcsok) és a binary rész.
    """
    output = []
    for item in items:
        # A copy of the request body, so that the original item is not modified.
        original_body = item["json"].get("body") or {}
        body = dict(original_body)

        # pop() also removes the attachments from the body.
        attachments = body.pop("attachments", None)
        if not isinstance(attachments, list):
            attachments = []

        binary = {}
        # enumerate() gives the position too: 0, 1, 2, ...
        for index, attachment in enumerate(attachments):
            # Skip empty or malformed entries; the key keeps the attachment's
            # original position.
            if not isinstance(attachment, dict) or not attachment.get("content"):
                continue
            binary["att" + str(index)] = to_binary_entry(attachment, index)

        attachment_keys = ",".join(binary.keys())
        output.append({"json": {"body": body, "attachmentKeys": attachment_keys}, "binary": binary})
    return output
