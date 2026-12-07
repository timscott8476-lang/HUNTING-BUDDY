import AsyncStorage from "@react-native-async-storage/async-storage";
import { StatusBar } from "expo-status-bar";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Linking,
  Modal,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StatusBar as NativeStatusBar,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

const COLORS = {
  ink: "#1C2920",
  forest: "#18251C",
  forestLight: "#26382A",
  moss: "#526747",
  lime: "#C2D385",
  paper: "#F5F3EA",
  card: "#FFFEFA",
  muted: "#7D857A",
  line: "#E8E6DC",
  orange: "#E99A52",
  red: "#B65E4C",
  white: "#FFFFFF",
};
const SETTINGS_KEY = "@hunting-buddy/settings";
const TASKS_KEY = "@hunting-buddy/tasks";
const INITIAL_TASKS = [
  { id: "wind", task: "Check wind direction & stand location", completed: false },
  { id: "light", task: "Verify legal shooting light & moon transit", completed: false },
];
const ENV_API_URL = (process.env.EXPO_PUBLIC_API_URL || "").trim();

function cleanBaseUrl(value) {
  return value.trim().replace(/\/+$/, "");
}

function displayTime(value) {
  if (!value || value === "Unavailable") return "—";
  return value.replace(/\s+/g, " ").trim();
}

function SectionTitle({ title, trailing }) {
  return (
    <View style={styles.sectionHeading}>
      <Text style={styles.sectionTitle}>{title}</Text>
      {trailing}
    </View>
  );
}

function Card({ children, style }) {
  return <View style={[styles.card, style]}>{children}</View>;
}

function Metric({ label, value, detail }) {
  return (
    <View style={styles.metric}>
      <Text style={styles.metricLabel}>{label}</Text>
      <Text style={styles.metricValue}>{value || "—"}</Text>
      {detail ? <Text style={styles.metricDetail}>{detail}</Text> : null}
    </View>
  );
}

function TabButton({ icon, label, active, onPress }) {
  return (
    <Pressable onPress={onPress} style={styles.tabButton} accessibilityRole="button">
      <Text style={[styles.tabIcon, active && styles.tabActive]}>{icon}</Text>
      <Text style={[styles.tabLabel, active && styles.tabActive]}>{label}</Text>
    </Pressable>
  );
}

export default function App() {
  const [tab, setTab] = useState("Today");
  const [settings, setSettings] = useState({ apiUrl: ENV_API_URL, zipCode: "40202" });
  const [draftSettings, setDraftSettings] = useState(settings);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [tasks, setTasks] = useState([]);
  const [tasksReady, setTasksReady] = useState(false);
  const [weather, setWeather] = useState(null);
  const [astro, setAstro] = useState(null);
  const [markers, setMarkers] = useState([]);
  const [apiError, setApiError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [newTask, setNewTask] = useState("");
  const [chatText, setChatText] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [messages, setMessages] = useState([
    {
      id: "welcome",
      from: "buddy",
      text: "Ask me about wind, weather, moon times, or your saved hunt markers.",
    },
  ]);

  useEffect(() => {
    let active = true;
    Promise.all([AsyncStorage.getItem(SETTINGS_KEY), AsyncStorage.getItem(TASKS_KEY)])
      .then(([savedSettings, savedTasks]) => {
        if (!active) return;
        if (savedSettings) {
          const parsed = JSON.parse(savedSettings);
          setSettings({
            apiUrl: cleanBaseUrl(parsed.apiUrl || ENV_API_URL),
            zipCode: parsed.zipCode || "40202",
          });
        }
        if (savedTasks) {
          setTasks(JSON.parse(savedTasks));
        } else {
          setTasks(INITIAL_TASKS);
        }
        setTasksReady(true);
      })
      .catch((error) => {
        console.warn("Could not load saved hunt data:", error);
        if (active) {
          setTasks(INITIAL_TASKS);
          setTasksReady(true);
        }
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!tasksReady) return;
    AsyncStorage.setItem(TASKS_KEY, JSON.stringify(tasks)).catch((error) =>
      console.warn("Could not save hunt checklist:", error),
    );
  }, [tasks, tasksReady]);

  const loadFieldData = useCallback(async () => {
    const base = cleanBaseUrl(settings.apiUrl);
    if (!base) {
      setApiError("Connect your Hunting Buddy server in Settings to load live field data.");
      setWeather(null);
      setAstro(null);
      setMarkers([]);
      return;
    }
    setApiError("");
    const results = await Promise.allSettled([
      fetch(`${base}/weather?zip_code=${encodeURIComponent(settings.zipCode)}`).then((r) =>
        r.ok ? r.json() : Promise.reject(new Error(`Weather request failed (${r.status})`)),
      ),
      fetch(`${base}/astronomy?zip_code=${encodeURIComponent(settings.zipCode)}`).then((r) =>
        r.ok ? r.json() : Promise.reject(new Error(`Sun and moon request failed (${r.status})`)),
      ),
      fetch(`${base}/markers`).then((r) =>
        r.ok ? r.json() : Promise.reject(new Error(`Marker request failed (${r.status})`)),
      ),
    ]);
    const messages = [];
    if (results[0].status === "fulfilled") setWeather(results[0].value);
    else {
      setWeather(null);
      messages.push("Weather");
    }
    if (results[1].status === "fulfilled") setAstro(results[1].value?.data || null);
    else {
      setAstro(null);
      messages.push("sun & moon");
    }
    if (results[2].status === "fulfilled") setMarkers(results[2].value);
    else {
      setMarkers([]);
      messages.push("saved markers");
    }
    if (messages.length) {
      setApiError(`Couldn't load ${messages.join(", ")}. Check the server address and try again.`);
    }
  }, [settings.apiUrl, settings.zipCode]);

  useEffect(() => {
    if (tasksReady) loadFieldData();
  }, [loadFieldData, tasksReady]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await loadFieldData();
    } finally {
      setRefreshing(false);
    }
  }, [loadFieldData]);

  const weatherData = weather?.status === "demo_mode" ? weather.demo_data : weather;
  const locationName = weather?.city || weather?.zip_code || `ZIP ${settings.zipCode}`;
  const sun = astro?.sun_transits || {};
  const moon = astro?.moon_transits || {};
  const phase = astro?.moon_phase || {};
  const pendingCount = tasks.filter((task) => !task.completed).length;

  const addTask = () => {
    const value = newTask.trim();
    if (!value) return;
    setTasks((current) => [...current, { id: `${Date.now()}`, task: value, completed: false }]);
    setNewTask("");
  };

  const askBuddy = async () => {
    const prompt = chatText.trim();
    if (!prompt || chatBusy) return;
    const userMessage = { id: `${Date.now()}`, from: "you", text: prompt };
    setMessages((current) => [...current, userMessage]);
    setChatText("");
    setChatBusy(true);
    try {
      const base = cleanBaseUrl(settings.apiUrl);
      if (!base) throw new Error("Connect your Hunting Buddy server in Settings first.");
      const response = await fetch(`${base}/ai/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, zip_code: settings.zipCode }),
      });
      if (!response.ok) throw new Error(`Buddy request failed (${response.status}).`);
      const data = await response.json();
      setMessages((current) => [
        ...current,
        { id: `${Date.now()}-reply`, from: "buddy", text: data.response },
      ]);
    } catch (error) {
      setMessages((current) => [
        ...current,
        { id: `${Date.now()}-error`, from: "buddy", text: error.message },
      ]);
    } finally {
      setChatBusy(false);
    }
  };

  const saveSettings = async () => {
    const zipCode = draftSettings.zipCode.trim();
    if (!/^\d{5}$/.test(zipCode)) {
      Alert.alert("Check ZIP code", "Enter a valid 5-digit US ZIP code.");
      return;
    }
    const next = { apiUrl: cleanBaseUrl(draftSettings.apiUrl), zipCode };
    try {
      await AsyncStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
      setSettings(next);
      setSettingsOpen(false);
    } catch (error) {
      Alert.alert("Couldn't save settings", error.message);
    }
  };

  const content = useMemo(() => {
    if (tab === "Today") {
      return (
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.moss} />}
        >
          <View style={styles.hero}>
            <View style={styles.brandLine}>
              <Text style={styles.brandMark}>HB</Text>
              <Text style={styles.brandOverline}>FIELD COMPANION</Text>
            </View>
            <Text style={styles.heroTitle}>HUNTING{"\n"}BUDDY</Text>
            <Text style={styles.heroLocation}>⌖  {locationName}  ·  {settings.zipCode}</Text>
            <View style={styles.heroBottom}>
              <View>
                <Text style={styles.heroTemp}>
                  {weatherData?.temperature != null ? `${Math.round(weatherData.temperature)}°` : "—"}
                </Text>
                <Text style={styles.heroCondition}>{weatherData?.condition || "FIELD CONDITIONS"}</Text>
              </View>
              <View style={styles.windPill}>
                <Text style={styles.windLabel}>WIND</Text>
                <Text style={styles.windValue}>
                  {weatherData?.wind_direction || "—"}  {weatherData?.wind_speed_mph != null ? `${weatherData.wind_speed_mph} mph` : ""}
                </Text>
              </View>
            </View>
            <View style={styles.heroAccent} />
          </View>

          {apiError ? (
            <Pressable style={styles.notice} onPress={() => setSettingsOpen(true)}>
              <Text style={styles.noticeIcon}>!</Text>
              <Text style={styles.noticeText}>{apiError}  <Text style={styles.noticeLink}>SET UP →</Text></Text>
            </Pressable>
          ) : null}

          <View style={styles.metricsRow}>
            <Metric label="FEELS LIKE" value={weatherData?.feels_like != null ? `${Math.round(weatherData.feels_like)}°` : "—"} />
            <Metric label="PRESSURE" value={weatherData?.pressure_inhg != null ? `${weatherData.pressure_inhg}` : "—"} detail="inHg" />
            <Metric label="HUMIDITY" value={weatherData?.humidity != null ? `${weatherData.humidity}%` : "—"} />
          </View>

          <SectionTitle title="FIELD WINDOWS" trailing={<Text style={styles.dateLabel}>SUN + MOON</Text>} />
          <Card>
            <View style={styles.timeRow}>
              <View style={styles.timeGlyph}><Text style={styles.glyphText}>☼</Text></View>
              <View style={styles.timeInfo}><Text style={styles.timeTitle}>Sunrise</Text><Text style={styles.timeCaption}>First light {displayTime(sun.civil_dawn)}</Text></View>
              <Text style={styles.timeValue}>{displayTime(sun.sunrise)}</Text>
            </View>
            <View style={styles.hairline} />
            <View style={styles.timeRow}>
              <View style={[styles.timeGlyph, styles.moonGlyph]}><Text style={styles.glyphText}>☾</Text></View>
              <View style={styles.timeInfo}><Text style={styles.timeTitle}>Moon overhead</Text><Text style={styles.timeCaption}>{phase.phase_name || "Moon transit"}</Text></View>
              <Text style={styles.timeValue}>{displayTime(moon.moon_transit)}</Text>
            </View>
            <View style={styles.hairline} />
            <View style={styles.timeRow}>
              <View style={[styles.timeGlyph, styles.sunsetGlyph]}><Text style={styles.glyphText}>◒</Text></View>
              <View style={styles.timeInfo}><Text style={styles.timeTitle}>Sunset</Text><Text style={styles.timeCaption}>Last light {displayTime(sun.civil_dusk)}</Text></View>
              <Text style={styles.timeValue}>{displayTime(sun.sunset)}</Text>
            </View>
          </Card>

          <SectionTitle title="READY FOR THE WOODS?" trailing={<Text style={styles.dateLabel}>{pendingCount} LEFT</Text>} />
          <Pressable style={styles.checklistPreview} onPress={() => setTab("Checklist")}>
            <View style={styles.previewCheck}><Text style={styles.previewCheckMark}>✓</Text></View>
            <View style={styles.previewCopy}>
              <Text style={styles.previewTitle}>{pendingCount ? "Your hunt checklist" : "You're all set"}</Text>
              <Text style={styles.previewSubtitle}>{pendingCount ? `${tasks.find((task) => !task.completed)?.task || "Review your gear"}` : "Every item is checked off."}</Text>
            </View>
            <Text style={styles.previewArrow}>→</Text>
          </Pressable>

          {markers.length ? (
            <>
              <SectionTitle title="SAVED SPOTS" trailing={<Pressable onPress={() => setTab("Map")}><Text style={styles.seeAll}>SEE ALL →</Text></Pressable>} />
              <Card style={styles.spotCard}>
                <Text style={styles.spotName}>{markers[0].name}</Text>
                <Text style={styles.spotCaption}>{markers[0].category || "Hunt spot"}  ·  {markers.length} saved {markers.length === 1 ? "spot" : "spots"}</Text>
              </Card>
            </>
          ) : null}
          <Text style={styles.footerNote}>HUNT SMART. STAY SAFE. LEAVE NO TRACE.</Text>
        </ScrollView>
      );
    }

    if (tab === "Checklist") {
      return (
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.moss} />}
        >
          <Text style={styles.pageEyebrow}>BEFORE YOU HEAD OUT</Text>
          <Text style={styles.pageTitle}>Hunt checklist</Text>
          <Text style={styles.pageSubtitle}>Your list stays on this device—even when you lose signal.</Text>
          <View style={styles.addTaskRow}>
            <TextInput
              value={newTask}
              onChangeText={setNewTask}
              onSubmitEditing={addTask}
              placeholder="Add an item to your list"
              placeholderTextColor={COLORS.muted}
              style={styles.taskInput}
              returnKeyType="done"
              accessibilityLabel="New checklist item"
            />
            <Pressable style={styles.addButton} onPress={addTask} accessibilityLabel="Add checklist item"><Text style={styles.addButtonText}>+</Text></Pressable>
          </View>
          <Text style={styles.listCount}>{pendingCount} TO DO  ·  {tasks.length - pendingCount} DONE</Text>
          <Card style={styles.taskCard}>
            {tasks.map((task, index) => (
              <View key={task.id}>
                {index > 0 ? <View style={styles.hairline} /> : null}
                <View style={styles.taskRow}>
                  <Pressable
                    onPress={() => setTasks((current) => current.map((item) => item.id === task.id ? { ...item, completed: !item.completed } : item))}
                    style={[styles.checkbox, task.completed && styles.checkboxDone]}
                    accessibilityRole="checkbox"
                    accessibilityState={{ checked: task.completed }}
                    accessibilityLabel={task.task}
                  >
                    {task.completed ? <Text style={styles.checkboxTick}>✓</Text> : null}
                  </Pressable>
                  <Text style={[styles.taskText, task.completed && styles.taskTextDone]}>{task.task}</Text>
                  <Pressable onPress={() => setTasks((current) => current.filter((item) => item.id !== task.id))} style={styles.removeTask} accessibilityLabel={`Delete ${task.task}`}>
                    <Text style={styles.removeTaskText}>×</Text>
                  </Pressable>
                </View>
              </View>
            ))}
            {!tasks.length ? <Text style={styles.emptyText}>Add a few reminders for your next trip.</Text> : null}
          </Card>
          <View style={styles.safetyNote}>
            <Text style={styles.safetyHeading}>A QUICK REMINDER</Text>
            <Text style={styles.safetyText}>Tell someone where you're going, check local regulations, and carry a reliable way to communicate.</Text>
          </View>
        </ScrollView>
      );
    }

    if (tab === "Spots") {
      return (
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.moss} />}
        >
          <Text style={styles.pageEyebrow}>YOUR HUNTING AREA</Text>
          <Text style={styles.pageTitle}>Saved spots</Text>
          <Text style={styles.pageSubtitle}>Your stands and trail-camera locations from the connected server.</Text>
          {markers.length ? markers.map((marker) => (
            <Pressable
              key={marker.id}
              style={styles.markerCard}
              onPress={() => Linking.openURL(`https://maps.google.com/?q=${marker.lat},${marker.lon}`)}
            >
              <View style={styles.markerPin}><Text style={styles.markerPinText}>⌖</Text></View>
              <View style={styles.markerInfo}>
                <Text style={styles.markerName}>{marker.name}</Text>
                <Text style={styles.markerCategory}>{marker.category || "Hunt spot"}</Text>
                {marker.notes ? <Text style={styles.markerNotes}>{marker.notes}</Text> : null}
                <Text style={styles.markerCoords}>{Number(marker.lat).toFixed(4)}°  {Number(marker.lon).toFixed(4)}°</Text>
              </View>
              <Text style={styles.previewArrow}>↗</Text>
            </Pressable>
          )) : (
            <Card style={styles.emptyCard}>
              <Text style={styles.emptyIcon}>⌖</Text>
              <Text style={styles.emptyTitle}>No saved spots yet</Text>
              <Text style={styles.emptyText}>Connect your server and add stands or trail cameras in your HUNTING BUDDY map.</Text>
            </Card>
          )}
          {apiError ? <Text style={styles.inlineError}>{apiError}</Text> : null}
          <Pressable style={styles.outlineButton} onPress={onRefresh}><Text style={styles.outlineButtonText}>↻  REFRESH SPOTS</Text></Pressable>
        </ScrollView>
      );
    }

    return (
      <KeyboardAvoidingView style={styles.chatScreen} behavior={Platform.OS === "ios" ? "padding" : undefined} keyboardVerticalOffset={92}>
        <View style={styles.chatTop}>
          <Text style={styles.pageEyebrow}>YOUR FIELD ASSISTANT</Text>
          <Text style={styles.pageTitle}>Buddy</Text>
          <Text style={styles.pageSubtitle}>Practical answers, grounded in your local hunt data.</Text>
        </View>
        <ScrollView
          style={styles.messages}
          contentContainerStyle={styles.messageList}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.moss} />}
        >
          {messages.map((message) => (
            <View key={message.id} style={[styles.messageBubble, message.from === "you" ? styles.userBubble : styles.buddyBubble]}>
              {message.from === "buddy" ? <Text style={styles.messageLabel}>BUDDY</Text> : null}
              <Text style={[styles.messageText, message.from === "you" && styles.userMessageText]}>{message.text}</Text>
            </View>
          ))}
          {chatBusy ? <ActivityIndicator color={COLORS.moss} style={styles.chatLoading} /> : null}
        </ScrollView>
        <View style={styles.composer}>
          <TextInput
            value={chatText}
            onChangeText={setChatText}
            onSubmitEditing={askBuddy}
            placeholder="Ask your hunting buddy…"
            placeholderTextColor={COLORS.muted}
            style={styles.composerInput}
            returnKeyType="send"
            accessibilityLabel="Message your hunting buddy"
          />
          <Pressable onPress={askBuddy} disabled={chatBusy || !chatText.trim()} style={[styles.sendButton, (!chatText.trim() || chatBusy) && styles.sendDisabled]}>
            <Text style={styles.sendButtonText}>↑</Text>
          </Pressable>
        </View>
      </KeyboardAvoidingView>
    );
  }, [
    apiError, chatBusy, chatText, locationName, markers, messages, newTask, onRefresh, pendingCount,
    refreshing, settings.apiUrl, settings.zipCode, sun, moon, phase, tab, tasks, weatherData,
  ]);

  return (
    <View style={styles.app}>
      <StatusBar style="light" backgroundColor={COLORS.forest} />
      <View style={styles.topBar}>
        <View style={styles.topBrand}>
          <View style={styles.topLogo}><Text style={styles.topLogoText}>HB</Text></View>
          <Text style={styles.topWordmark}>HUNTING BUDDY</Text>
        </View>
        <Pressable
          style={styles.settingsButton}
          onPress={() => {
            setDraftSettings(settings);
            setSettingsOpen(true);
          }}
          accessibilityLabel="Open settings"
        >
          <Text style={styles.settingsGlyph}>⚙</Text>
        </Pressable>
      </View>
      <View style={styles.body}>{content}</View>
      <View style={[styles.tabBar, { paddingBottom: Math.max(NativeStatusBar.currentHeight ? 4 : 8, 8) }]}>
        <TabButton icon="◉" label="Today" active={tab === "Today"} onPress={() => setTab("Today")} />
        <TabButton icon="☷" label="Checklist" active={tab === "Checklist"} onPress={() => setTab("Checklist")} />
        <TabButton icon="⌖" label="Spots" active={tab === "Spots"} onPress={() => setTab("Spots")} />
        <TabButton icon="✳" label="Buddy" active={tab === "Buddy"} onPress={() => setTab("Buddy")} />
      </View>
      <Modal visible={settingsOpen} transparent animationType="slide" onRequestClose={() => setSettingsOpen(false)}>
        <View style={styles.modalBackdrop}>
          <View style={styles.settingsSheet}>
            <View style={styles.sheetHandle} />
            <Text style={styles.sheetEyebrow}>PERSONALIZE YOUR FIELD DATA</Text>
            <Text style={styles.sheetTitle}>Settings</Text>
            <Text style={styles.inputLabel}>SERVER ADDRESS</Text>
            <TextInput
              value={draftSettings.apiUrl}
              onChangeText={(apiUrl) => setDraftSettings((current) => ({ ...current, apiUrl }))}
              placeholder="https://your-hunting-buddy-server.com"
              placeholderTextColor={COLORS.muted}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              style={styles.settingsInput}
            />
            <Text style={styles.inputHint}>Include the protocol, for example http://192.168.1.10:8000</Text>
            <Text style={[styles.inputLabel, styles.zipLabel]}>HUNT AREA ZIP CODE</Text>
            <TextInput
              value={draftSettings.zipCode}
              onChangeText={(zipCode) => setDraftSettings((current) => ({ ...current, zipCode }))}
              placeholder="40202"
              placeholderTextColor={COLORS.muted}
              keyboardType="number-pad"
              maxLength={5}
              style={styles.settingsInput}
            />
            <Pressable style={styles.saveButton} onPress={saveSettings}><Text style={styles.saveButtonText}>SAVE SETTINGS</Text></Pressable>
            <Pressable style={styles.cancelButton} onPress={() => setSettingsOpen(false)}><Text style={styles.cancelButtonText}>CANCEL</Text></Pressable>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  app: { flex: 1, backgroundColor: COLORS.paper, paddingTop: Platform.OS === "android" ? NativeStatusBar.currentHeight || 0 : 0 },
  topBar: { height: 58, backgroundColor: COLORS.forest, flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 20 },
  topBrand: { flexDirection: "row", alignItems: "center", gap: 10 },
  topLogo: { width: 30, height: 30, borderRadius: 9, backgroundColor: COLORS.lime, justifyContent: "center", alignItems: "center" },
  topLogoText: { color: COLORS.forest, fontSize: 11, fontWeight: "900", letterSpacing: -0.5 },
  topWordmark: { color: COLORS.white, fontSize: 12, fontWeight: "800", letterSpacing: 1.8 },
  settingsButton: { width: 36, height: 36, alignItems: "center", justifyContent: "center" },
  settingsGlyph: { color: "#D8DEC9", fontSize: 21 },
  body: { flex: 1 },
  scrollContent: { paddingHorizontal: 20, paddingTop: 16, paddingBottom: 28 },
  hero: { minHeight: 232, backgroundColor: COLORS.forest, borderRadius: 19, padding: 21, overflow: "hidden", marginBottom: 15 },
  brandLine: { flexDirection: "row", alignItems: "center", gap: 8 },
  brandMark: { color: COLORS.lime, fontSize: 10, fontWeight: "900", letterSpacing: 0.6 },
  brandOverline: { color: "#A6B19D", fontSize: 9, fontWeight: "700", letterSpacing: 2 },
  heroTitle: { color: COLORS.white, fontSize: 31, fontWeight: "900", letterSpacing: 2.5, lineHeight: 33, marginTop: 12 },
  heroLocation: { color: "#BEC8B7", fontSize: 11, marginTop: 8, fontWeight: "500" },
  heroBottom: { marginTop: 15, flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between" },
  heroTemp: { color: COLORS.white, fontSize: 38, fontWeight: "700", lineHeight: 42 },
  heroCondition: { color: "#C6CFBD", fontSize: 9, letterSpacing: 1.3, marginTop: 2, textTransform: "uppercase" },
  windPill: { backgroundColor: "#2B3D30", borderWidth: 1, borderColor: "#415442", borderRadius: 11, paddingVertical: 8, paddingHorizontal: 12, marginBottom: 2 },
  windLabel: { color: "#AAB69D", fontSize: 8, letterSpacing: 1.4, fontWeight: "800" },
  windValue: { color: COLORS.white, fontSize: 12, fontWeight: "700", marginTop: 3 },
  heroAccent: { position: "absolute", right: -49, top: -63, width: 174, height: 174, borderRadius: 100, borderWidth: 1, borderColor: "#354637" },
  notice: { flexDirection: "row", alignItems: "center", backgroundColor: "#F3E9D5", borderRadius: 11, padding: 11, marginBottom: 14, gap: 9 },
  noticeIcon: { color: "#9B6932", fontSize: 14, fontWeight: "900" },
  noticeText: { flex: 1, color: "#765B39", fontSize: 11, lineHeight: 16 },
  noticeLink: { color: "#62472B", fontWeight: "900", letterSpacing: 0.5 },
  metricsRow: { flexDirection: "row", backgroundColor: COLORS.card, borderRadius: 13, paddingVertical: 13, marginBottom: 23, borderWidth: 1, borderColor: COLORS.line },
  metric: { flex: 1, alignItems: "center", borderRightWidth: 1, borderColor: COLORS.line },
  metricLabel: { color: COLORS.muted, fontSize: 8, fontWeight: "800", letterSpacing: 1 },
  metricValue: { color: COLORS.ink, fontSize: 18, fontWeight: "800", marginTop: 5 },
  metricDetail: { color: COLORS.muted, fontSize: 9, marginTop: -1 },
  sectionHeading: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: 10, marginTop: 2 },
  sectionTitle: { color: COLORS.ink, fontSize: 12, fontWeight: "900", letterSpacing: 1.05 },
  dateLabel: { color: COLORS.muted, fontSize: 8, fontWeight: "800", letterSpacing: 1 },
  card: { backgroundColor: COLORS.card, borderRadius: 14, borderWidth: 1, borderColor: COLORS.line, paddingHorizontal: 15, marginBottom: 22 },
  timeRow: { minHeight: 59, flexDirection: "row", alignItems: "center" },
  timeGlyph: { width: 33, height: 33, borderRadius: 10, backgroundColor: "#F5F0DC", justifyContent: "center", alignItems: "center" },
  moonGlyph: { backgroundColor: "#E9EBE0" },
  sunsetGlyph: { backgroundColor: "#F5E9DD" },
  glyphText: { color: COLORS.moss, fontSize: 18, fontWeight: "600" },
  timeInfo: { flex: 1, marginLeft: 11 },
  timeTitle: { color: COLORS.ink, fontSize: 12, fontWeight: "700" },
  timeCaption: { color: COLORS.muted, fontSize: 9, marginTop: 3 },
  timeValue: { color: COLORS.ink, fontSize: 12, fontWeight: "800" },
  hairline: { height: 1, backgroundColor: COLORS.line },
  checklistPreview: { flexDirection: "row", alignItems: "center", padding: 14, borderRadius: 13, backgroundColor: "#E9EDDF", marginBottom: 21 },
  previewCheck: { width: 34, height: 34, borderRadius: 11, backgroundColor: COLORS.moss, alignItems: "center", justifyContent: "center" },
  previewCheckMark: { color: COLORS.white, fontSize: 16, fontWeight: "700" },
  previewCopy: { flex: 1, marginLeft: 11 },
  previewTitle: { color: COLORS.ink, fontSize: 12, fontWeight: "800" },
  previewSubtitle: { color: "#687363", fontSize: 10, marginTop: 4 },
  previewArrow: { color: COLORS.moss, fontSize: 18, fontWeight: "700" },
  seeAll: { color: COLORS.moss, fontSize: 9, fontWeight: "900", letterSpacing: 0.6 },
  spotCard: { paddingVertical: 14, marginBottom: 15 },
  spotName: { color: COLORS.ink, fontSize: 13, fontWeight: "800" },
  spotCaption: { color: COLORS.muted, fontSize: 10, marginTop: 5 },
  footerNote: { textAlign: "center", color: "#9A9F91", fontSize: 8, letterSpacing: 1.3, fontWeight: "800", marginTop: 5, marginBottom: 4 },
  pageEyebrow: { color: COLORS.moss, fontSize: 9, fontWeight: "900", letterSpacing: 1.7, marginTop: 7 },
  pageTitle: { color: COLORS.ink, fontSize: 28, lineHeight: 34, fontWeight: "900", letterSpacing: -0.6, marginTop: 7 },
  pageSubtitle: { color: COLORS.muted, fontSize: 12, lineHeight: 18, marginTop: 5, marginBottom: 22 },
  addTaskRow: { flexDirection: "row", gap: 9, marginBottom: 20 },
  taskInput: { flex: 1, height: 47, borderRadius: 12, paddingHorizontal: 14, backgroundColor: COLORS.card, borderWidth: 1, borderColor: COLORS.line, color: COLORS.ink, fontSize: 12 },
  addButton: { width: 47, height: 47, borderRadius: 12, backgroundColor: COLORS.forest, alignItems: "center", justifyContent: "center" },
  addButtonText: { color: COLORS.white, fontSize: 26, lineHeight: 29, fontWeight: "400" },
  listCount: { color: COLORS.muted, fontSize: 9, fontWeight: "900", letterSpacing: 1, marginBottom: 9 },
  taskCard: { paddingHorizontal: 14, marginBottom: 20 },
  taskRow: { minHeight: 58, flexDirection: "row", alignItems: "center", gap: 11 },
  checkbox: { width: 21, height: 21, borderRadius: 7, borderWidth: 1.5, borderColor: "#AEB5A6", alignItems: "center", justifyContent: "center" },
  checkboxDone: { backgroundColor: COLORS.moss, borderColor: COLORS.moss },
  checkboxTick: { color: COLORS.white, fontSize: 12, fontWeight: "900" },
  taskText: { flex: 1, color: COLORS.ink, fontSize: 12, lineHeight: 17 },
  taskTextDone: { color: COLORS.muted, textDecorationLine: "line-through" },
  removeTask: { width: 30, height: 38, justifyContent: "center", alignItems: "center" },
  removeTaskText: { color: "#A4A79D", fontSize: 22, fontWeight: "300" },
  emptyText: { color: COLORS.muted, fontSize: 11, lineHeight: 17, paddingVertical: 16 },
  safetyNote: { borderRadius: 13, backgroundColor: "#E9EDDF", padding: 15 },
  safetyHeading: { color: COLORS.moss, fontSize: 9, letterSpacing: 1.2, fontWeight: "900" },
  safetyText: { color: "#626C5D", fontSize: 11, lineHeight: 17, marginTop: 7 },
  markerCard: { flexDirection: "row", alignItems: "center", padding: 14, backgroundColor: COLORS.card, borderRadius: 14, borderWidth: 1, borderColor: COLORS.line, marginBottom: 10 },
  markerPin: { width: 38, height: 38, borderRadius: 12, backgroundColor: "#E9EDDF", alignItems: "center", justifyContent: "center" },
  markerPinText: { color: COLORS.moss, fontSize: 22 },
  markerInfo: { flex: 1, marginLeft: 12 },
  markerName: { color: COLORS.ink, fontSize: 13, fontWeight: "800" },
  markerCategory: { color: COLORS.moss, fontSize: 9, fontWeight: "800", marginTop: 4, textTransform: "uppercase", letterSpacing: 0.6 },
  markerNotes: { color: COLORS.muted, fontSize: 10, lineHeight: 15, marginTop: 5 },
  markerCoords: { color: "#969C90", fontSize: 9, marginTop: 6 },
  emptyCard: { alignItems: "center", padding: 22, marginTop: 8 },
  emptyIcon: { fontSize: 30, color: COLORS.moss, marginBottom: 8 },
  emptyTitle: { color: COLORS.ink, fontSize: 14, fontWeight: "800" },
  inlineError: { color: COLORS.red, fontSize: 11, lineHeight: 17, marginTop: 12 },
  outlineButton: { height: 44, borderWidth: 1, borderColor: "#C8CDBF", borderRadius: 12, alignItems: "center", justifyContent: "center", marginTop: 16 },
  outlineButtonText: { color: COLORS.moss, fontSize: 10, letterSpacing: 1, fontWeight: "900" },
  chatScreen: { flex: 1, paddingHorizontal: 20, paddingTop: 14, paddingBottom: 10 },
  chatTop: {},
  messages: { flex: 1 },
  messageList: { paddingTop: 5, paddingBottom: 16, gap: 11 },
  messageBubble: { maxWidth: "88%", borderRadius: 15, padding: 13 },
  buddyBubble: { alignSelf: "flex-start", backgroundColor: COLORS.card, borderWidth: 1, borderColor: COLORS.line, borderBottomLeftRadius: 4 },
  userBubble: { alignSelf: "flex-end", backgroundColor: COLORS.forest, borderBottomRightRadius: 4 },
  messageLabel: { color: COLORS.moss, fontSize: 8, letterSpacing: 1.1, fontWeight: "900", marginBottom: 5 },
  messageText: { color: COLORS.ink, fontSize: 12, lineHeight: 18 },
  userMessageText: { color: COLORS.white },
  chatLoading: { alignSelf: "flex-start", margin: 8 },
  composer: { flexDirection: "row", alignItems: "center", backgroundColor: COLORS.card, borderRadius: 14, borderWidth: 1, borderColor: COLORS.line, paddingLeft: 13, paddingRight: 5, height: 51, marginTop: 8 },
  composerInput: { flex: 1, height: "100%", color: COLORS.ink, fontSize: 12 },
  sendButton: { width: 39, height: 39, borderRadius: 12, backgroundColor: COLORS.forest, alignItems: "center", justifyContent: "center" },
  sendDisabled: { opacity: 0.45 },
  sendButtonText: { color: COLORS.white, fontSize: 21, fontWeight: "700", marginTop: -1 },
  tabBar: { height: 62, paddingHorizontal: 10, paddingTop: 7, backgroundColor: COLORS.card, borderTopWidth: 1, borderTopColor: COLORS.line, flexDirection: "row", justifyContent: "space-around" },
  tabButton: { flex: 1, alignItems: "center", justifyContent: "center", gap: 2 },
  tabIcon: { color: "#8D9588", fontSize: 18, height: 22 },
  tabLabel: { color: "#858C80", fontSize: 9, fontWeight: "700" },
  tabActive: { color: COLORS.moss },
  modalBackdrop: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(12, 19, 14, 0.52)" },
  settingsSheet: { backgroundColor: COLORS.paper, borderTopLeftRadius: 23, borderTopRightRadius: 23, paddingHorizontal: 22, paddingTop: 11, paddingBottom: Platform.OS === "ios" ? 34 : 24 },
  sheetHandle: { alignSelf: "center", width: 38, height: 4, borderRadius: 4, backgroundColor: "#CDD0C5", marginBottom: 19 },
  sheetEyebrow: { color: COLORS.moss, fontSize: 9, fontWeight: "900", letterSpacing: 1.3 },
  sheetTitle: { color: COLORS.ink, fontSize: 25, fontWeight: "900", marginTop: 5, marginBottom: 21 },
  inputLabel: { color: COLORS.ink, fontSize: 9, fontWeight: "900", letterSpacing: 1, marginBottom: 8 },
  settingsInput: { height: 48, borderRadius: 11, borderWidth: 1, borderColor: COLORS.line, backgroundColor: COLORS.card, paddingHorizontal: 13, color: COLORS.ink, fontSize: 12 },
  inputHint: { color: COLORS.muted, fontSize: 9, lineHeight: 14, marginTop: 7 },
  zipLabel: { marginTop: 19 },
  saveButton: { height: 49, borderRadius: 12, backgroundColor: COLORS.forest, alignItems: "center", justifyContent: "center", marginTop: 22 },
  saveButtonText: { color: COLORS.white, fontSize: 10, fontWeight: "900", letterSpacing: 1.4 },
  cancelButton: { height: 42, alignItems: "center", justifyContent: "center", marginTop: 3 },
  cancelButtonText: { color: COLORS.muted, fontSize: 10, fontWeight: "800", letterSpacing: 1.2 },
});
