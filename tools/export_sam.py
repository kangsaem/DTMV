"""MobileSAM(Apache-2.0, ChaoningZhang/MobileSAM) → assets/sam/ ONNX 두 개 (사람 지정용, v0.9.7).
준비: pip install torch timm onnx · MobileSAM 저장소의 mobile_sam/ 폴더와 weights/mobile_sam.pt 를 이 스크립트 실행 폴더에.
  sam_encoder.onnx  image [1,3,1024,1024] (긴 변 1024 로 줄이고 0~255 기준 ImageNet 평균·표준편차 정규화, 오른쪽·아래 0 채움) → image_embeddings [1,256,64,64]
  sam_decoder.onnx  image_embeddings, point_coords [1,N,2](1024 좌표), point_labels [1,N](1 포함 · 0 제외 · 2·3 박스 모서리 · -1 빈 점)
                    → low_res_masks [1,1,256,256](로짓, 1024 정사각 기준) · iou [1,1]
"""
import sys, torch
sys.path.insert(0, '.')
from mobile_sam import sam_model_registry
from mobile_sam.utils.onnx import SamOnnxModel
sam = sam_model_registry['vit_t'](checkpoint='mobile_sam.pt').eval()
class Enc(torch.nn.Module):
    def __init__(s, m): super().__init__(); s.m = m
    def forward(s, image): return s.m.image_encoder(image)
class Dec(torch.nn.Module):
    def __init__(s, m): super().__init__(); s.o = SamOnnxModel(m, return_single_mask=False); s.m = m
    def forward(s, image_embeddings, point_coords, point_labels):
        sp = s.o._embed_points(point_coords, point_labels)
        dense = s.m.prompt_encoder.no_mask_embed.weight.reshape(1, -1, 1, 1).expand(1, -1, 64, 64)
        masks, iou = s.m.mask_decoder.predict_masks(image_embeddings=image_embeddings, image_pe=s.m.prompt_encoder.get_dense_pe(), sparse_prompt_embeddings=sp, dense_prompt_embeddings=dense)
        return masks[:, 0:1], iou[:, 0:1]   # 박스 프롬프트 = 단일 마스크(0번)
with torch.no_grad():
    torch.onnx.export(Enc(sam), torch.randn(1, 3, 1024, 1024), 'sam_encoder.onnx', input_names=['image'], output_names=['image_embeddings'], opset_version=17, dynamo=False)
    torch.onnx.export(Dec(sam), (torch.randn(1, 256, 64, 64), torch.rand(1, 2, 2) * 1024, torch.tensor([[2., 3.]])), 'sam_decoder.onnx',
                      input_names=['image_embeddings', 'point_coords', 'point_labels'], output_names=['low_res_masks', 'iou'],
                      dynamic_axes={'point_coords': {1: 'n'}, 'point_labels': {1: 'n'}}, opset_version=17, dynamo=False)
print('ok')
