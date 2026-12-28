#pragma once
#include <string>

namespace overlay::chat {

// 한 프레임의 채팅창을 그린다 (ImGui::NewFrame 과 Render 사이).
void Draw(float width, float height);
void Toggle();
// 키보드/IME 입력을 순서대로 쌓는다: 확정된 글자(result)와 조합 중인 글자(composing).
void PushText(const std::string& result, const std::string& composing);
// 방금 메시지를 보냈으면 true (IME 조합을 취소해야 함). 읽으면 지워진다.
bool TakeSubmitted();

}  // namespace overlay::chat
