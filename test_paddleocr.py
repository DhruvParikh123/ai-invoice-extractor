from documents.services.ocr_service import extract_text_from_image

IMAGE_PATH = "media/invoices/test_invoice.png"


print("=" * 70)
print("PaddleOCR Invoice OCR Test")
print("=" * 70)

text = extract_text_from_image(IMAGE_PATH)

print("\nExtracted Text:")
print("-" * 70)
print(text)
print("-" * 70)

print(f"\nCharacters extracted: {len(text)}")

if text.strip():
    print("\nOCR TEST PASSED")
else:
    print("\nOCR TEST FAILED")