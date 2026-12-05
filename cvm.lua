local urlparse = require("socket.url")
local https = require("ssl.https")
local cjson = require("cjson")

local item_dir = os.getenv("item_dir")
local warc_file_base = os.getenv("warc_file_base")
local item_map = cjson.decode(os.getenv("item_map") or "{}")

local item_type = nil
local item_value = nil
local item_name = nil
local item_key = nil

local url_count = 0
local tries = 0
local downloaded = {}
local addedtolist = {}
local abortgrab = false
local killgrab = false
local logged_response = false
local status_code = 0
local retry_url = false

local discovered_outlinks = {}
local discovered_items = {}
local bad_items = {}
local ids = {}

abort_item = function(item)
  abortgrab = true
  if not item then
    item = item_name
  end
  if item and not bad_items[item] then
    io.stdout:write("Aborting item " .. item .. ".\n")
    io.stdout:flush()
    bad_items[item] = true
  end
end

kill_grab = function()
  io.stdout:write("Aborting crawling.\n")
  io.stdout:flush()
  killgrab = true
end

find_item = function(url)
  if item_map[url] then
    local mapped = item_map[url]
    local t, v = string.match(mapped, "^([^:]+):(.+)$")
    if t and v then
      return { ["type"] = t, ["value"] = v, ["raw"] = mapped }
    end
  end
  local p, s, v = string.match(
    url,
    "^https?://www%.rad%.cvm%.gov%.br/ENET/frmDownloadDocumento%.aspx%?.*numProtocolo=([0-9]+).*numSequencia=([0-9]+).*numVersao=([0-9]+)"
  )
  if p and s and v then
    local val = p .. ":" .. s .. ":" .. v
    return { ["type"] = "doc", ["value"] = val, ["raw"] = "doc:" .. val }
  end
  return nil
end

set_item = function(url)
  if ids[url] then
    return nil
  end
  local found = find_item(url)
  if found then
    local new_key = found["type"] .. ":" .. found["value"]
    if new_key ~= item_key then
      ids = {}
      item_key = new_key
      item_type = found["type"]
      item_value = found["value"]
      item_name = found["raw"] or new_key
      ids[url] = true
      abortgrab = false
      tries = 0
      retry_url = false
      io.stdout:write("Archiving item " .. item_name .. "\n")
      io.stdout:flush()
    end
  end
end

allowed = function(url, parenturl)
  if ids[url] then
    return true
  end
  local found = find_item(url)
  if found then
    local k = found["type"] .. ":" .. found["value"]
    if k == item_key then
      return true
    end
    discovered_items[found["raw"] or k] = true
    return false
  end
  return false
end

wget.callbacks.download_child_p = function(urlpos, parent, depth, start_url_parsed, iri, verdict, reason)
  return false
end

wget.callbacks.get_urls = function(file, url, is_css, iri)
  downloaded[url] = true
  return {}
end

wget.callbacks.write_to_warc = function(url, http_stat)
  status_code = http_stat["statcode"]
  set_item(url["url"])

  url_count = url_count + 1
  io.stdout:write(url_count .. "=" .. status_code .. " " .. url["url"] .. " \n")
  io.stdout:flush()
  logged_response = true

  if not item_name then
    error("No item name found.")
  end
  if abortgrab then
    return false
  end
  if http_stat["res"] < 0 then
    retry_url = true
    return false
  end
  if status_code == 404 then
    retry_url = false
    return false
  end
  if status_code ~= 200 then
    retry_url = true
    return false
  end
  if http_stat["contlen"] >= 0 and http_stat["len"] ~= http_stat["contlen"] then
    retry_url = true
    return false
  end
  if http_stat["len"] == 0 then
    -- Empty 200 on CVM indicates missing/unavailable document
    retry_url = false
    return false
  end

  retry_url = false
  tries = 0
  return true
end

wget.callbacks.httploop_result = function(url, err, http_stat)
  status_code = http_stat["statcode"]
  set_item(url["url"])

  if not logged_response then
    url_count = url_count + 1
    io.stdout:write(url_count .. "=" .. status_code .. " " .. url["url"] .. " \n")
    io.stdout:flush()
    retry_url = true
  end
  logged_response = false

  if killgrab then
    return wget.actions.ABORT
  end
  if abortgrab then
    abort_item()
    return wget.actions.EXIT
  end

  if status_code == 0 or http_stat["res"] < 0 or retry_url then
    tries = tries + 1
    if tries > 5 then
      tries = 0
      abort_item()
      return wget.actions.EXIT
    end
    local sleep_time = math.max(2, math.random(
      math.floor(math.pow(2, tries - 0.5)),
      math.floor(math.pow(2, tries))
    ))
    os.execute("sleep " .. sleep_time)
    return wget.actions.CONTINUE
  end

  downloaded[url["url"]] = true
  tries = 0
  return wget.actions.NOTHING
end

wget.callbacks.finish = function(start_time, end_time, wall_time, numurls, total_downloaded_bytes, total_download_time)
  local file = io.open(item_dir .. "/" .. warc_file_base .. "_bad-items.txt", "w")
  if file then
    for item, _ in pairs(bad_items) do
      file:write(item .. "\n")
    end
    file:close()
  end

  local backfeed_map = {}
  local items_key = os.getenv("CVM_ITEMS_BACKFEED_KEY")
  local urls_key = os.getenv("CVM_URLS_BACKFEED_KEY")
  if items_key and items_key ~= "" then
    backfeed_map[items_key] = discovered_items
  end
  if urls_key and urls_key ~= "" then
    backfeed_map[urls_key] = discovered_outlinks
  end

  for key, data in pairs(backfeed_map) do
    local payload = nil
    local count = 0
    for item, _ in pairs(data) do
      payload = payload and (payload .. "\0" .. item) or item
      count = count + 1
      if count == 1000 then
        https.request("https://legacy-api.arpa.li/backfeed/legacy/" .. key, payload .. "\0")
        payload = nil
        count = 0
      end
    end
    if payload then
      https.request("https://legacy-api.arpa.li/backfeed/legacy/" .. key, payload .. "\0")
    end
  end
end

wget.callbacks.before_exit = function(exit_status, exit_status_string)
  if killgrab then
    return wget.exits.IO_FAIL
  end
  if abortgrab then
    abort_item()
  end
  return exit_status
end
