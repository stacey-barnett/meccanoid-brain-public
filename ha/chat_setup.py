import asyncio,json,httpx
from ws import call,E
H={"Authorization":"Bearer "+E["HA_PUB_TOKEN"]}; B=E.get("HA_URL","http://homeassistant.local:8123")
SHUT=r"(shut ?down|power ?(off|down)|turn (yourself |the robot )?off|reboot|halt)"
script={"alias":"Meccanoid chat send","icon":"mdi:send","mode":"queued","description":"Send dashboard text box to the brain exactly like the buttons (conversation.process). Shutdown needs 'confirm shutdown'. Reboot needs 'confirm reboot'.",
 "sequence":[
  {"variables":{"t":"{{ states('input_text.meccanoid_command') | trim }}"}},
  {"condition":"template","value_template":"{{ t | length > 0 and t not in ['unknown','unavailable'] }}"},
  {"action":"input_text.set_value","target":{"entity_id":"input_text.meccanoid_command"},"data":{"value":""}},
  {"choose":[
   {"conditions":[{"condition":"template","value_template":"{{ (t | lower) == 'confirm reboot' }}"}],
    "sequence":[{"action":"conversation.process","data":{"agent_id":"conversation.extended_openai_conversation","text":"reboot the robot"},"response_variable":"r"},
                {"variables":{"reply":"{{ r.response.speech.plain.speech }}"}}]},
   {"conditions":[{"condition":"template","value_template":"{{ t | lower | regex_search('(re ?boot|restart)') and (t | lower) != 'confirm reboot' }}"}],
    "sequence":[{"variables":{"reply":"Reboot needs confirmation. Type: confirm reboot"}}]},
   {"conditions":[{"condition":"template","value_template":"{{ t | lower | regex_search('"+SHUT+"') and (t | lower) != 'confirm shutdown' }}"}],
    "sequence":[{"variables":{"reply":"Shutdown needs confirmation. Type: confirm shutdown"}}]},
   {"conditions":[{"condition":"template","value_template":"{{ (t | lower) == 'confirm shutdown' }}"}],
    "sequence":[{"action":"conversation.process","data":{"agent_id":"conversation.extended_openai_conversation","text":"shut down the robot"},"response_variable":"r"},
                {"variables":{"reply":"{{ r.response.speech.plain.speech }}"}}]}],
   "default":[{"action":"conversation.process","data":{"agent_id":"conversation.extended_openai_conversation","text":"{{ t }}"},"response_variable":"r"},
              {"variables":{"reply":"{{ r.response.speech.plain.speech }}"}}]},
  {"action":"input_text.set_value","target":{"entity_id":"input_text.meccanoid_last_reply"},"data":{"value":"{{ ('> ' ~ t ~ ' | ' ~ reply)[:255] }}"}},
  {"action":"persistent_notification.create","data":{"title":"Meccanoid chat: {{ t }}","message":"{{ reply }}","notification_id":"meccanoid_last_action"}}]}
async def main():
    have=[x["id"] for x in (await call([{"type":"input_text/list"}]))[0]["result"]]
    for oid,name,mx in [("meccanoid_command","Meccanoid command",255),("meccanoid_last_reply","Meccanoid last reply",255)]:
        if oid not in have: print(oid,(await call([{"type":"input_text/create","name":name,"max":mx,"mode":"text","icon":"mdi:message-text"}]))[0]["success"])
    r=httpx.post(B+"/api/config/script/config/meccanoid_chat_send",headers=H,json=script); print("script",r.status_code)
    cfg=json.load(open("/Users/YOUR_USER/meccanoid-brain-v2/robot-dashboard.bak-20261103-chat.json"))
    cards=cfg["views"][0]["cards"]; cards[:]=[c for c in cards if c.get("title")!="Chat command"]
    cards.insert(3,{"type":"entities","title":"Chat command","entities":[
      {"entity":"input_text.meccanoid_command","name":"Type a command (Enter, then Send)"},
      {"type":"button","name":"Send","icon":"mdi:send","action_name":"SEND","tap_action":{"action":"perform-action","perform_action":"script.meccanoid_chat_send"}},
      {"entity":"input_text.meccanoid_last_reply","name":"Last reply"}]})
    print("dash",(await call([{"type":"lovelace/config/save","url_path":"robot-meccanoid","config":cfg}]))[0]["success"])
if __name__ == "__main__":
    asyncio.run(main())
